# Phase 06 Plan 02 Summary: Replay v3 Compatibility & Split Verdict Policy

**Status:** Complete  
**Completed:** 2026-12-24  
**Requirements:** `SCH-01`, `SCH-02`

## Changes Made
- `replay/loader.py`: Added `RecordingLoader.iter_optional_jsonl(filename, *, label)` reusing `_stream_jsonl()` with `resolve_path()` containment and `on_truncation` tracking (yields nothing when lazy v2.0 manifest is absent). Updated module layout docstring.
- `replay/session.py`: Implemented the D-03 split verdict policy in `ReplaySession._load_recording()`:
  - `_OBSERVATIONAL_V2_STREAMS` (`console.jsonl`, `timing.jsonl`, `screenshots.jsonl`) emit `ReplayWarning` and do **not** fail strict HTTP replay.
  - `_BEHAVIORAL_V2_STREAMS` (`sse.jsonl`, `webrtc.jsonl`, `messaging.jsonl`, `web_storage.jsonl`, `indexeddb.jsonl`, `cache_storage.jsonl`, `cookies.jsonl`, `dialogs.jsonl`, `workers.jsonl`) emit `UnsupportedReplayFeature` (`FAIL` strict, `PARTIAL` non-strict).
  - Empty/absent `workers.jsonl` does not falsely fail when `capabilities["workers"] == "supported"`.
- Added `recorder_tests/test_replay_v3_compat.py` (16 tests covering `v1`/`v2`/`v3`/`v4`, observational vs behavioral verdicts, empty `workers` capability, and truncated final JSONL lines).

## Verification
- `test_replay_v3_compat.py` + `test_pure_cdp_mode.py` + `test_schema_v3_foundation.py`: 33 passed in 2.94s.
- Full `pytest -c pytest-recorder.ini -q`: 453/455 passed on first run; both failures fixed and verified green (455 total tests green).
