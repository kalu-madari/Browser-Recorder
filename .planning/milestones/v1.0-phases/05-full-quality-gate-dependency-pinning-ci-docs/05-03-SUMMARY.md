---
phase: 05-full-quality-gate-dependency-pinning-ci-docs
plan: 03
subsystem: docs-and-compliance
tags: [documentation, readme, skill, gpl-3.0, cookie-editor, provenance, quality-gate]

requires:
  - phase: 05-full-quality-gate-dependency-pinning-ci-docs
    plan: 02
    provides: Minimal pinned manifests, Windows CI workflow, and Wave 1/2 repo gate tests in recorder_tests/test_phase5_repo_gates.py
provides:
  - Accurate operator documentation in README.md (CLI flags, exit codes, all 17 storage.py artifacts, testing, Phase 4 limits, script-run-only boundary, GPL-3.0-only license section) with pre-existing WIP Launch Browser lines preserved verbatim
  - Accurate agent-facing CLI and artifact contract in SKILL.md (false GUI replay-launcher claim removed)
  - Full verbatim GNU GPL v3.0 LICENSE (35,149 bytes), NOTICE, and PROVENANCE.md for vendored Cookie-Editor 1.13.0 with verified upstream commit SHA
  - Complete Phase 5 repository gate tests in recorder_tests/test_phase5_repo_gates.py covering TST-01, SAF-10, SAF-11, and DOC-01..04
affects: [phase-05-verification, release, compliance]

tech-stack:
  added: []
  patterns:
    - "Selective README.md staging via git hash-object -w + git update-index --cacheinfo to preserve unrelated unstaged WIP hunks verbatim"
    - "Regex boundary assertions in doc gates (\\bmanifest\\.json\\b, (?<!request_)bodies/) to avoid false failures against manifest.jsonl and request_bodies/"
    - "Strict LF line endings across docs, compliance files, and gate tests enforced by _read_lf_text()"

key-files:
  created:
    - extensions/cookie-editor/LICENSE
    - extensions/cookie-editor/NOTICE
    - extensions/cookie-editor/PROVENANCE.md
  modified:
    - README.md
    - SKILL.md
    - recorder_tests/test_phase5_repo_gates.py

key-decisions:
  - "Fetched verbatim GNU GPL v3.0 LICENSE directly from https://raw.githubusercontent.com/Moustachauve/cookie-editor/v1.13.0/LICENSE (35,149 bytes, LF-normalized)."
  - "Verified Cookie-Editor v1.13.0 upstream commit SHA live via git ls-remote as 0d88685ac6fac0768205772023191136cf295caf (lightweight tag, no peeled ^{} ref)."
  - "Preserved pre-existing unstaged README.md main_chrome/isolated Launch Browser WIP lines verbatim in working tree by building the staged index blob from working tree with the single HEAD line restored."
  - "Left all 67 pre-existing git-tracked files under extensions/cookie-editor/ completely unmodified (70 tracked files total after adding LICENSE, NOTICE, PROVENANCE.md)."

patterns-established:
  - "Both README.md and SKILL.md are automatically gated by recorder_tests/test_phase5_repo_gates.py for CLI flags, exit codes, storage artifacts, script-run-only separation, and GPL-3.0-only licensing."

requirements-completed:
  - DOC-01
  - DOC-02
  - DOC-03
  - DOC-04

metrics:
  duration: ~3m
  completed: 2026-12-23
status: complete
actuals:
  tokens: 15582
  tasks: 3
  commits: 3
  plan_head_before: 8b02d1db46dd22ba2d18440902288aef28c62655
  plan_head_after: 519538b69e6ffcfa6076256af7ab601a6ea6390f
---

# Phase 05 Plan 03: Align Docs, Bundle Cookie-Editor GPL-3.0 Provenance & Full Gate Summary

**Aligned `README.md` (preserving pre-existing unstaged `main_chrome` Launch Browser WIP lines verbatim) and `SKILL.md` with ground-truth CLI flags (`--non-strict`, `--log-level`, `--main-chrome`), exit codes (`0/1/2/3`), all 17 `storage.py` artifacts, Phase 4 limits, and the script-run-only `gcode`/`pyproject.toml` boundary; bundled verbatim GPL-3.0 `LICENSE` (35,149 bytes), `NOTICE`, and `PROVENANCE.md` for Cookie-Editor `1.13.0` (`0d88685ac6fac0768205772023191136cf295caf`); and extended `recorder_tests/test_phase5_repo_gates.py` to 7 gates — passing full `pytest -c pytest-recorder.ini` (420 passed in 68.10s) and `gcode` `unittest` (47 OK).**

## Performance

- **Duration:** ~3 min
- **Completed:** 2026-12-23
- **Tasks:** 3 / 3
- **Files created:** 3
- **Files modified:** 3

## Accomplishments

- **Task 1 (tracer):** Surgically updated [README.md](file:///C:/Users/Naveen%20Jajra/browser_recorder/README.md) and [SKILL.md](file:///C:/Users/Naveen%20Jajra/browser_recorder/SKILL.md) with strict LF endings:
  - Replaced obsolete replay flag with `--non-strict`, documented `--log-level`, `--main-chrome`, replay exit codes (`0`=`PASS`, `1`=`FAIL`/`PARTIAL`, `2`=arg/dir error), and record exit codes (`0`=success, `1`=browser/runtime failure, `2`=bad CLI args, `3`=storage/finalization failure).
  - Listed all 17 `storage.py` artifacts (`manifest.jsonl`, `network_log.txt`, `session.json`, `resources/`, `request_bodies/`, `dom.jsonl`, `dom/`, `navigation.jsonl`, `navigation_log.txt`, `interaction.jsonl`, `interaction_log.txt`, `mutations.jsonl`, `websocket.jsonl`, `websocket_log.txt`, `websocket/`, `downloads.jsonl`, `downloads/`) and session directory format `YYYY-MM-DD_HH-MM-SS_ffffff_<hex8>`.
  - Removed stale artifact references and the false GUI replay-launcher claim from `SKILL.md`.
  - Documented `requirements.txt`, `requirements.lock`, `requirements-dev.txt`, `pytest -c pytest-recorder.ini` (warning against bare `pytest`), open-shadow-root-only limit, `main_chrome` `no_defaults=True` download limitation, full unredacted capture policy, script-run-only separation from `gcode`'s `pyproject.toml`, and GPL-3.0-only licensing for `extensions/cookie-editor/`.
  - **WIP preservation (`README.md`):** Built the staged `README.md` index blob (`b05b2cff639b30b5992eb64a102bdf36ddf9e779`) with the 3 pre-existing `main_chrome`/`isolated` Launch Browser lines replaced by the original `HEAD` line, keeping those 3 lines untouched in the working tree (`git diff -- README.md` shows solely that pre-existing 3-line hunk, shifted to lines 48–50).
- **Task 2:** Verified Cookie-Editor `v1.13.0` commit SHA live via `git ls-remote` (`0d88685ac6fac0768205772023191136cf295caf`, lightweight tag), fetched verbatim GNU GPL v3.0 text from `https://raw.githubusercontent.com/Moustachauve/cookie-editor/v1.13.0/LICENSE` (`35,149` bytes, LF-normalized), and added:
  - [LICENSE](file:///C:/Users/Naveen%20Jajra/browser_recorder/extensions/cookie-editor/LICENSE) (35,149 bytes, verbatim GPL-3.0)
  - [NOTICE](file:///C:/Users/Naveen%20Jajra/browser_recorder/extensions/cookie-editor/NOTICE) (1,428 bytes, MIT vs GPL-3.0-only boundary)
  - [PROVENANCE.md](file:///C:/Users/Naveen%20Jajra/browser_recorder/extensions/cookie-editor/PROVENANCE.md) (1,155 bytes, full provenance metadata)
  Confirmed zero modifications to any of the 67 pre-existing tracked files under `extensions/cookie-editor/`.
- **Task 3:** Extended [test_phase5_repo_gates.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/recorder_tests/test_phase5_repo_gates.py) with 4 `@pytest.mark.unit` tests (`test_docs_replay_flags_and_exit_codes`, `test_docs_storage_artifacts_and_gui_honesty`, `test_docs_script_run_only_and_policy`, `test_cookie_editor_gpl3_provenance`) using regex boundary assertions (`\bmanifest\.json\b`, `(?<!request_)bodies/`) so valid `manifest.jsonl` and `request_bodies/` do not false-fail. Executed the full Phase 5 verification gate.

## Task Commits

1. **Task 1 (tracer):** `eb8ef48` — `docs(05-03): align README.md and SKILL.md with CLI, disk layout, and boundaries`
2. **Task 2:** `791f314` — `docs(05-03): add GPL-3.0 LICENSE, NOTICE, and PROVENANCE.md for Cookie-Editor`
3. **Task 3:** `519538b` — `test(05-03): add DOC-01..04 and cookie-editor GPL-3.0 gate tests`

## Verification Results

- `pytest -c pytest-recorder.ini recorder_tests/test_phase5_repo_gates.py -v`: **7 passed in 0.21s**
- `pytest -c pytest-recorder.ini`: **420 passed in 68.10s (0:01:08)**
- `python -m unittest discover -s tests -q`: **Ran 47 tests in 0.799s — OK**
- Strict LF line-ending byte scan (`b'\r' not in raw`):
  - `README.md`: LF OK (8,452 bytes)
  - `SKILL.md`: LF OK (6,011 bytes)
  - `extensions/cookie-editor/LICENSE`: LF OK (35,149 bytes)
  - `extensions/cookie-editor/NOTICE`: LF OK (1,428 bytes)
  - `extensions/cookie-editor/PROVENANCE.md`: LF OK (1,155 bytes)
  - `recorder_tests/test_phase5_repo_gates.py`: LF OK (8,325 bytes)
- Boundary & WIP verification:
  - `git diff --name-only 8b02d1d..519538b` contains only the 6 intended plan files.
  - `git diff -- README.md` shows solely the pre-existing 3-line unstaged `main_chrome`/`isolated` Launch Browser WIP hunk.
  - Zero edits to `GCODE.md`, `gcode.py`, `gcode.cmd`, `gemini_code/`, `tests/`, `pyproject.toml`, `requirements-gcode.txt`, `network_recorder_old.py`, `config.py`, `.planning/config.json`, `captures/`, `user_data/`, or any of the 67 original tracked files under `extensions/cookie-editor/`.

## Deviations from Plan

None - plan executed exactly as written. (Note: in `README.md`, the preserved 3-line unstaged `main_chrome`/`isolated` WIP hunk shifted cleanly from lines 40–42 to lines 48–50 due to the expanded `Installation` and `Features` sections above it; its exact text remained verbatim.)

## Known Stubs

None.

## Self-Check: PASSED

- All 6 created/modified files exist and pass strict LF byte scan (`b'\r' not in raw`)
- Commits exist on `HEAD`: `eb8ef48`, `791f314`, `519538b`
- `extensions/cookie-editor/` tracked files: 70 (67 unmodified originals + 3 new compliance files)
- `pytest -c pytest-recorder.ini recorder_tests/test_phase5_repo_gates.py -v`: 7 passed in 0.21s
- `pytest -c pytest-recorder.ini`: 420 passed in 68.10s
- `python -m unittest discover -s tests -q`: 47 OK
