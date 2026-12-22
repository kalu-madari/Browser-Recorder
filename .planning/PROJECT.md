# Browser Recorder

## What This Is

Browser Recorder is a Python 3.10+ / Playwright desktop (Tkinter GUI) and headless CLI tool that captures browser sessions — network transactions (CDP + Playwright dual-source), request/response bodies, WebSockets, DOM snapshots, navigations, interactions, mutations, and downloads — to disk as JSONL/binary capture directories, paired with an offline Strict Mock Mode replay engine (`replay/`). It is used by operators, automated agents (`SKILL.md` / `record_cli.py`), and CI workflows that need faithful, reproducible session capture and offline replay.

## Core Value

Recording and replay must be **truthful and strictly bounded**: records exist only inside the chosen Start/Stop interval with accurate correlation and failure reporting, disk/memory/path boundaries are enforced, and replay `PASS` (exit 0) means the capture was actually isolated and completely replayed with zero false passes.

## Requirements

### Validated

- ✓ Desktop Tkinter GUI (`main.py`, `gui.py`) with browser launch/stop, mode selector (`main_chrome` / `isolated`), live stats, and 2,000-row capped Treeview — existing
- ✓ Headless recording CLI (`record_cli.py`) driving `BrowserManager`, `NetworkRecorder`, and `StorageManager` — existing
- ✓ Dual-source CDP + Playwright capture and `FrameRegistry` frame identity tracking (`browser_manager.py`, `network_recorder.py`) — existing
- ✓ Thread-safe JSONL/binary session storage with SHA-256 resource digests (`storage.py`, `models.py`, `resource_classifier.py`) — existing
- ✓ Offline replay foundation (`replay/`, `replay_cli.py`) with `ReplaySession`, `RecordingLoader`, `RequestMatcher`, `NetworkInterceptor`, `PageManager`, and `SequenceCoordinator` — existing
- ✓ Full unredacted capture of every tab, password, token, cookie, and input value — intentional existing behavior (explicitly retained)

### Active

#### 1. Recording & Data Integrity (R1–R14)
- [ ] **R1 (High)**: Enforce Start/Stop as a true capture boundary using `IDLE -> RECORDING -> DRAINING -> SEALED` across all browser/DOM/interaction/navigation/mutation/download/network entry points (`browser_manager.py`, `network_recorder.py`)
- [ ] **R2 (High)**: Refuse to correlate on fingerprint collisions (`AMBIGUOUS_COLLISION` state) instead of blind `pop(0)` without URL/method/independent identity (`network_recorder.py`)
- [ ] **R3 (High)**: Shared response-body finalization routine for every completed transaction with a response and no saved resource so Path-2 correlation preserves bodies (`network_recorder.py`)
- [ ] **R4 (Medium)**: Track body-read success separately from body length so valid empty `200`/HEAD responses are not flagged as `Body unavailable` (`network_recorder.py`)
- [ ] **R5 (Medium)**: Link duplicate CDP + Playwright failures with `failure_group_id`/ambiguity link and consume one physical failure during replay (`network_recorder.py`, `replay/`)
- [ ] **R6 (Medium)**: Move blocking body reads and disk I/O outside event paths and the recorder lock via a bounded persistence worker (`network_recorder.py`)
- [ ] **R7 (Medium)**: Invoke `__recorder_serializeDOM` with correct escaping so DOM snapshots capture shadow trees, or explicitly document shadow DOM limitation (`browser_manager.py`)
- [ ] **R8 (Medium)**: Save downloads to disk via `download.path()` with real path, SHA-256 hash, and completion/failure status instead of fake `success=True` (`browser_manager.py`, `storage.py`)
- [ ] **R9 (Medium)**: Fix `FrameRegistry.remove_frame` leak by discarding GUIDs from `_page_frames` and deleting empty sets (`network_recorder.py`)
- [ ] **R10 (Medium)**: Remove/bound write-only `recent_navs` and purge page/frame bookkeeping maps on detach/page close (`browser_manager.py`)
- [ ] **R11 (Medium)**: Add delayed reconciliation/finalization with grace period for successful CDP-only pending records (`network_recorder.py`)
- [ ] **R12 (Medium)**: Reset `loader_to_seq` and `recorded_hosts` at session start/end (`network_recorder.py`)
- [ ] **R13 (Low)**: Wire dead/misleading config flags where practical, remove/document fixed ones, and explicitly state capture is full/unredacted (`config.py`, docs)
- [ ] **R14 (Low)**: Add `schema_version` to session metadata and manifests with validation/migration handling (`storage.py`, `replay/loader.py`)

#### 2. Capture Safety, Storage, CLI & GUI (S1–S11)
- [ ] **S1 (High)**: Prevent session directory collisions/truncation using microseconds + UUID, `exist_ok=False`, and refusing to reinitialize existing captures (`storage.py`)
- [ ] **S2 (High)**: Enforce response and request body size limits before unbounded RAM accumulation (streaming/temp file cutoff or preflight policy + request-body cap) (`network_recorder.py`, `storage.py`)
- [ ] **S3 (High)**: Persist WebSocket frames incrementally to disk instead of retaining all frames in RAM (`network_recorder.py`, `models.py`, `storage.py`)
- [ ] **S4 (High)**: Separate browser-control and UI-event queues; bound/drop/drain UI events in headless CLI mode (`record_cli.py`, `network_recorder.py`, `browser_manager.py`)
- [ ] **S5 (High)**: Propagate storage write failures via structured results/session error state; fail finalize and CLI exit nonzero on required write failure (`storage.py`, `record_cli.py`, `network_recorder.py`)
- [ ] **S6 (High)**: Canonicalize and enforce capture-root containment in `replay/loader.py` `resolve_path` to prevent path traversal / arbitrary file read (`replay/loader.py`)
- [ ] **S7 (Medium)**: Fix CLI startup failure cleanup, validate duration (reject negative/NaN), wrap in `try/finally`, and establish single finalize owner (`record_cli.py`, `network_recorder.py`)
- [ ] **S8 (Medium)**: Stop blocking the Tkinter thread during Stop/flush (`gui.py`, `network_recorder.py`)
- [ ] **S9 (Medium)**: Whitelist safe extension characters (`[a-z0-9]{1,9}`) with MIME/`.bin` fallback to eliminate Windows filename hazards (`resource_classifier.py`)
- [ ] **S10 (Low)**: Pin tested Playwright version(s) with lockfile/constraints file (`requirements.txt` / lockfile)
- [ ] **S11 (Low)**: Add CI workflow running the real recorder test suite and lock dependencies

#### 3. Replay Engine Truthfulness & Isolation (P1–P7)
- [ ] **P1 (High)**: Make strict `PASS` require zero fatals, zero pending required transactions, and zero required unsupported features (popup/secondary pages, navigation errors, no-nav, WS/interactions/mutations/downloads), with explicit non-strict partial policy (`replay/session.py`)
- [ ] **P2 (High)**: Wire `SequenceCoordinator.notify()` on fulfill/abort and validate expected ordering (`replay/session.py`, `replay/coordinator.py`, `replay/network.py`)
- [ ] **P3 (High)**: Enforce offline strict-replay isolation: block/emulate WebSockets, disable/intercept service workers, address `ignore_https_errors`, and verify with real socket/WS outbound tests (`replay/session.py`, `replay/network.py`)
- [ ] **P4 (High)**: Strict request matching: hash actual recorded binary request bytes, require exact body equality, and include full response identity (status, headers, body hash, error) in interchangeability checks (`replay/matcher.py`)
- [ ] **P5 (High)**: Never swallow `route.fulfill` / `route.abort` failures or coerce missing/zero status to `200`; consume pending only after confirmed dispatch (`replay/network.py`)
- [ ] **P6 (Medium)**: Surface malformed final JSONL lines as corruption warning/fatal per policy rather than silently skipping (`replay/loader.py`, `replay/session.py`)
- [ ] **P7 (Medium)**: Eliminate redundant full-memory passes in replay loading/matching (single-pass or bounded/spilled index) and document memory limits (`replay/loader.py`, `replay/matcher.py`, `replay/session.py`)

#### 4. Tests & Quality Gate (T1)
- [ ] **T1 (High)**: Replace broken `run_all.bat` harness with a real `pytest`/`unittest` suite featuring real assertions, timeouts, ephemeral ports, fail-fast nonzero exits, declared dev dependencies (including `websockets`), and covering existing tracked unit/replay tests (`test_replay_foundation.py`, `test_recorder_unit.py`) plus new regression tests for all fixed findings

#### 5. Docs, Packaging & Licensing (D1–D4)
- [ ] **D1 (Low)**: Fix replay flag in `README.md` (`--no-strict` -> `--non-strict`)
- [ ] **D2 (Low)**: Align documented capture filenames in `README.md` and `SKILL.md` (`manifest.jsonl`, `resources/`, `interaction.jsonl`)
- [ ] **D3 (Low)**: Bundle GPL-3.0 license text, notices, and vendor provenance for `extensions/cookie-editor/`
- [ ] **D4 (Low)**: Document Browser Recorder as script-run-only (clearly separated from `pyproject.toml`, which belongs to unrelated `gcode`)

### Out of Scope

- **Redacting or filtering captured sensitive data** — Capturing every tab, password, token, cookie, and input value is intentional product behavior. Only misleading flags/docs implying filtering are addressed (R13).
- **Modifying `gcode` / `gemini_code/` / `GCODE.md` / `gcode.py` / `tests/` / `pyproject.toml` packaging** — Those untracked files belong to an unrelated tool and must remain untouched.
- **Full interactive replay of user actions / WebSocket message emulation / mutation replay beyond strict blocking & truthfulness** — This milestone focuses on truthfulness, isolation, and defect remediation (P1–P7); rich interactive replay features are deferred unless explicitly requested later.

## Context

- **Codebase state:** Working tree contains uncommitted modifications across `README.md`, `browser_manager.py`, `config.py`, `gui.py`, `network_recorder.py`, and `record_cli.py`, plus untracked test scripts and audit reports. Codebase map is complete in `.planning/codebase/` (commit `2358e5e`).
- **Environment:** Windows (`win32`) primary observed OS, Python `3.12.10` (`requires-python >= 3.10`), Playwright `1.65.2` installed, Tkinter stdlib GUI.
- **Audit origin:** Comprehensive static audit of current working tree identified 37 findings across Recording & data integrity (R1–R14), Capture safety/storage/CLI/GUI (S1–S11), Replay engine (P1–P7), Tests/quality gate (T1), and Docs/packaging/licensing (D1–D4).
- **Recommended remediation order from audit:** `R1/R2/R3 + S1/S5` → `P1–P5` (replay truthfulness/isolation) → `S2–S4/S6` (resource & path safety) → `T1` test gate → remaining Medium/Low fixes + docs/licensing.

## Constraints

- **Compatibility**: Windows path and filename safety required (`resource_classifier.py`, `storage.py`, `replay/loader.py`); keep cross-platform Chrome detection working.
- **Data Policy**: Preserve full unredacted capture of every tab, password, token, cookie, and input value.
- **Repo Boundary**: Do not edit or delete unrelated `gcode` / `gemini_code/` files (`GCODE.md`, `gcode.py`, `gcode.cmd`, `gemini_code/`, `tests/`, `pyproject.toml`, `requirements-gcode.txt`).
- **Dependencies**: Keep runtime dependencies minimal and pinned (Playwright + explicit dev/test group for `websockets` / test runner).
- **Safety**: Do not run browser/runtime tests against real user profiles or overwrite existing `captures/` / `user_data/`.

## Key Decisions

| Decision | Rationale | Outcome |
|----------|-----------|---------|
| Full scope: all 37 audit findings (R1–R14, S1–S11, P1–P7, T1, D1–D4) | User wants complete remediation of High, Medium, and Low findings in this milestone | — Pending |
| R8: Save downloads to disk via `download.path()` with real path/hash | Ensures captured download artifacts actually exist on disk and status is truthful | — Pending |
| R13: Wire flags where practical, remove/document misleading ones | Avoid breaking useful settings while eliminating false expectations about filtering/unimplemented flags | — Pending |
| D4: Leave `gcode`/`gemini_code/` untouched & Out of Scope; document Browser Recorder as script-run-only | Keeps unrelated tool isolated and avoids unauthorized changes to `pyproject.toml` | — Pending |
| Follow audit remediation order (`R1/R2/R3 + S1/S5` → `P1–P5` → `S2–S4/S6` → `T1` → docs/licensing) | Establishes truthful capture & replay foundations before hardening, tests, and docs | — Pending |

## Evolution

This document evolves at phase transitions and milestone boundaries.

**After each phase transition** (via `/gsd-transition`):
1. Requirements invalidated? → Move to Out of Scope with reason
2. Requirements validated? → Move to Validated with phase reference
3. New requirements emerged? → Add to Active
4. Decisions to log? → Add to Key Decisions
5. "What This Is" still accurate? → Update if drifted

**After each milestone** (via `/gsd-complete-milestone`):
1. Full review of all sections
2. Core Value check — still the right priority?
3. Audit Out of Scope — reasons still valid?
4. Update Context with current state

---
*Last updated: 2026-12-22 after initialization*
