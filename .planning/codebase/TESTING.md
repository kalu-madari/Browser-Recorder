---
last_mapped_commit: 90a22c5bbd0a37099c741f6c406c71be4bbaeb1c
last_mapped_at: 2026-12-22
---
# Testing Patterns

**Analysis Date:** 2026-12-22

## Test Framework

**Runner:**
- Python standard library `unittest` (Python 3.12.10). No third-party test runner (`pytest`, `nose`, etc.) is configured or installed.
- Config: None (no `pytest.ini`, `setup.cfg`, or `[tool.pytest]` section in `pyproject.toml`).
- Batch runner for core browser integration tests: `run_all.bat`.

**Assertion Library:**
- Standard `unittest.TestCase` assertions (`assertEqual`, `assertIn`, `assertNotIn`, `assertTrue`, `assertFalse`, `assertIsNone`, `assertRaises`, `assertLess`) in `unittest` suites.
- Plain `assert` statements (and manual pass/fail printing with `sys.exit(...)`) in standalone root integration scripts such as `test_integration.py` and `test_frame_chain.py`.

**Run Commands:**
```bash
# Offline unit tests for gemini_code (47 tests, ~0.9s, no browser or network)
python -m unittest discover -s tests -v

# Offline unit tests for recorder/GUI/BrowserManager bugfixes (6 tests, ~6s, no browser)
python -m unittest test_recorder_unit.py -v

# Replay engine foundation tests (unit + 100k-record memory test + live browser integration)
python -m unittest test_replay_foundation.py -v

# Individual browser integration / reliability scripts
python test_integration.py
python test_dom_snapshots.py
python test_frame_chain.py

# Run the curated Windows batch suite (stops on first failure for the first 7 scripts)
run_all.bat
```
- Watch mode: Not supported (no watch tool installed).
- Coverage: Not configured (`coverage` / `pytest-cov` not installed).

## Test File Organization

**Location:**
The repository has **two separate test locations** with distinct scopes:

1. **`tests/` directory — `gemini_code` offline unit tests (4 files, 47 tests):**
   - `tests/test_agent_loop.py` — End-to-end `Agent.run_turn` loop with scripted fake LLM
   - `tests/test_protocol.py` — `parse_tool_calls` and `strip_tool_syntax` parser tests
   - `tests/test_stream.py` — `StreamFilter` chunked streaming display filter tests
   - `tests/test_tools.py` — `ToolBox` file, search, glob, shell, URL blocklist, and approval tests

2. **Root `test_*.py` scripts — `browser_recorder` and `replay` tests (42 files total):**
   - **Tracked `unittest` suites (3):**
     - `test_recorder_unit.py` — Fast offline unit tests using fakes (no browser required)
     - `test_replay_foundation.py` — `RecordingLoader`, `RequestMatcher`, `PageManager`, `SequenceCoordinator`, `NetworkInterceptor`, integration, adversarial, and `tracemalloc` performance tests
     - `test_dom_snapshots.py` — Browser-backed `unittest.TestCase` for DOM snapshots
   - **Tracked standalone integration/reliability scripts (16):**
     - Core suite in `run_all.bat`: `test_integration.py`, `test_duplicate_concurrent.py`, `test_advanced_features.py`, `test_websocket.py`, `test_dom_snapshots.py`, `test_navigation_history.py`, `test_interactions.py`
     - Reliability suite in `run_all.bat`: `test_reliability_post_bodies.py`, `test_reliability_tx_id.py`, `test_reliability_page_close.py`, `test_reliability_websockets.py`
     - Feature/regression scripts: `test_chardata_child_index.py`, `test_chardata_verify.py`, `test_cross_origin.py`, `test_dom_interaction.py`, `test_failed_requests5.py`, `test_frame_chain.py`, `test_registry_stress.py`
   - **Untracked local/experimental scripts (22):**
     - Includes `test_main_chrome_cdp.py` (uses `unittest.TestCase` + ephemeral port `0`), iterative variants (`test_failed_requests.py`–`test_failed_requests4.py`, `test_page_close_isolation2.py`, `test_page_close_isolation_api.py`, `test_page_close_leak.py`), adversarial/audit scripts (`test_adversarial_correlation.py`, `test_adversarial_frames.py`, `test_completeness_audit.py`, `test_correlation_state_machine.py`, `test_large_scale_stress.py`), and quick probes (`test_dl.py`, `test_frame_id.py`, `test_frame_mapping*.py`, `test_iframe_leak.py`, `test_post_body_integrity.py`, `test_timing_failed.py`, `test_transaction_id_uniqueness.py`).
   - Note: `tests/` has no `__init__.py` and is scoped solely to `gemini_code`, so `python -m unittest discover -s tests` does **not** run any recorder or replay tests.

**Naming:**
- Files: `test_<subsystem_or_behavior>.py`.
- `unittest` classes: `Test<Component>` in root tests (`TestRecordingLoader`, `TestRequestMatcher`, `TestNetworkRecorderFixes`, `TestGUIFixes`, `TestBrowserManagerFixes`) or `<Component>Tests` in `tests/` (`AgentLoopTests`, `ParseToolCallsTests`, `StreamFilterTests`, `ToolBoxTests`).
- Test methods: descriptive `test_<behavior_or_scenario>` names (e.g., `test_handle_page_close_cleans_pending_pw_and_preserves_other_pages`, `test_truncated_final_line_tolerated`, `test_edit_preserves_crlf`).

**Structure:**
```text
browser_recorder/
├── run_all.bat                  # Sequential runner for 11 browser tests
├── test_recorder_unit.py        # Offline unittest suite (recorder/GUI/BM)
├── test_replay_foundation.py    # Unit + integration + perf unittest suite (replay)
├── test_dom_snapshots.py        # Browser-backed unittest suite
├── test_*.py                    # Standalone Playwright + HTTPServer scripts
└── tests/                       # Offline unittest suite (gemini_code only)
    ├── test_agent_loop.py
    ├── test_protocol.py
    ├── test_stream.py
    └── test_tools.py
```

## Test Structure

**Suite Organization (offline `unittest` pattern — `tests/test_tools.py`):**
```python
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gemini_code.config import Settings
from gemini_code.tools import NeedsApproval, ToolBox


class ToolBoxTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.settings = Settings()
        self.settings.shell = "powershell" if os.name == "nt" else "bash"
        self.state = self.root / ".state"
        self.box = ToolBox(self.root, self.settings, state_dir=self.state)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_tool(self, name: str, args: dict, approved: bool = True):
        return self.box.execute(name, args, approved=approved)


if __name__ == "__main__":
    unittest.main()
```

**Suite Organization (standalone browser script pattern — `test_integration.py` / `test_reliability_post_bodies.py`):**
- Define a local `BaseHTTPRequestHandler` subclass overriding `log_message` to silence HTTP logs.
- Start `HTTPServer` / `ThreadingHTTPServer` on a daemon thread bound to `127.0.0.1`.
- Instantiate `StorageManager`, `queue.Queue`, `NetworkRecorder`, and `BrowserManager`.
- Call `recorder.start_recording()` and `bm.start()`, then poll `gui_msg_queue` until `{"type": "STATE", "state": "READY"}`.
- Sleep or drive actions, stop recorder and `BrowserManager` (`bm.stop()`, `bm.join(timeout=5)`), then read `manifest.jsonl` / `dom.jsonl` / `interaction.jsonl` and assert invariants.

**Patterns:**
- **Setup:** Use `tempfile.TemporaryDirectory()` (in `tests/`) or `tempfile.mkdtemp(prefix="test_...")` (in `test_recorder_unit.py`, `test_replay_foundation.py`, `test_main_chrome_cdp.py`). Avoid hardcoded output directory names for new tests.
- **Teardown:** Clean temporary directories with `self._tmp.cleanup()` or `shutil.rmtree(self.tmp_dir, ignore_errors=True)`. Restore patched module globals in `tearDown` (see `session_mod.SESSIONS_DIR = self._old_sessions` in `tests/test_agent_loop.py`).
- **Display gating:** Guard Tkinter GUI tests against headless environments with `except tk.TclError as exc: self.skipTest(f"Tk display unavailable: {exc}")` (`test_recorder_unit.py`).
- **Verbosity:** Root `unittest` suites (`test_recorder_unit.py`, `test_replay_foundation.py`) invoke `unittest.main(verbosity=2)`.

## Mocking

**Framework:** No `unittest.mock` (`MagicMock` / `patch`) is used anywhere in the repository. Tests rely on **minimal hand-written fake classes** (test doubles).

**Patterns:**

*Playwright object doubles (`test_recorder_unit.py`):*
```python
class _FakeImpl:
    def __init__(self, guid):
        self._guid = guid


class _FakePage:
    def __init__(self, page_id):
        self._page_id = page_id
        self.main_frame = None


class _FakeFrame:
    def __init__(self, guid, page, url="http://example.com/", name=""):
        self._impl_obj = _FakeImpl(guid)
        self.page = page
        self.url = url
        self.name = name


class _FakeRequest:
    def __init__(self, guid, url="http://example.com/api", method="GET",
                 frame=None, timing=None, failure="net::ERR_FAILED",
                 is_nav=False):
        self._impl_obj = _FakeImpl(guid)
        self.url = url
        self.method = method
        self.headers = {}
        self.resource_type = "xhr"
        self.frame = frame
        self.timing = timing
        self.failure = failure
        self._is_nav = is_nav
        self.post_data = None
        self.post_data_buffer = None

    def is_navigation_request(self):
        return self._is_nav

    def response(self):
        return None
```

*Playwright Route double (`test_replay_foundation.py`):*
```python
class _FakeRoute:
    """Minimal Playwright route double for testing."""

    def __init__(self, url, method, body=None):
        self._url = url
        self._method = method
        self._body = body
        self.fulfilled = None
        self.aborted = None
        self.continued = False

    def fulfill(self, **kwargs):
        self.fulfilled = kwargs

    def abort(self, reason="failed"):
        self.aborted = reason

    def continue_(self):
        self.continued = True
```

*Scripted async LLM fake (`tests/test_agent_loop.py`):*
```python
class FakeLLM:
    def __init__(self, script: list[str]):
        self.script = list(script)
        self.prompts: list[str] = []
        self.last_text = ""
        self.chat = SimpleNamespace(metadata=["cid-1", "rid-1", "rcid-1"])

    async def stream(self, prompt: str):
        self.prompts.append(prompt)
        text = self.script.pop(0) if self.script else "Finished."
        self.last_text = text
        for i in range(0, len(text), 9):
            yield text[i : i + 9]

    def new_chat(self, metadata=None) -> None:
        self.chat = SimpleNamespace(metadata=list(metadata or []))
```

**What to Mock / Fake:**
- Playwright boundary objects (`Request`, `Response`, `Frame`, `Page`, `Route`) in unit tests.
- External Gemini web LLM client (`FakeLLM`) in `tests/test_agent_loop.py`.
- Remote websites — replaced with in-process `http.server.HTTPServer` / `ThreadingHTTPServer` bound to `127.0.0.1` (no external internet required).
- `UI.write` and `UI.line` suppressed via `lambda` no-ops (`tests/test_agent_loop.py`).

**What NOT to Mock:**
- Filesystem storage (`StorageManager`, `RecordingLoader`, `ToolBox` file tools) — exercise real temporary directories, real JSONL serialization, and real SHA-256 verification.
- `RequestMatcher`, `SequenceCoordinator`, `FrameRegistry`, `parse_tool_calls`, and `StreamFilter` — test directly against real instances.

## Fixtures and Factories

**Test Data:**
Helper factory functions in `test_replay_foundation.py` build valid minimal capture directories and manifest entries:
```python
def _make_capture_dir():
    """Create a minimal valid capture directory structure."""
    d = tempfile.mkdtemp(prefix="test_replay_")
    os.makedirs(os.path.join(d, "resources"))
    os.makedirs(os.path.join(d, "request_bodies"))
    os.makedirs(os.path.join(d, "dom"))
    os.makedirs(os.path.join(d, "websocket"))
    with open(os.path.join(d, "session.json"), "w") as f:
        json.dump({"session_id": "test", "browser": "Chromium"}, f)
    for name in ("manifest.jsonl", "navigation.jsonl", "interaction.jsonl", "dom.jsonl"):
        open(os.path.join(d, name), "w").close()
    return d


def _make_txn(seq, url="http://example.com/", method="GET", status=200,
               body=b"hello", page_id="page-001", corr="PLAYWRIGHT_ONLY",
               post_data=None):
    sha = hashlib.sha256(body).hexdigest()
    return {
        "id": f"tx-{seq:06d}",
        "sequence": seq,
        "url": url,
        ...
    }
```

In `test_frame_chain.py`, `_make_server(port, routes)` dynamically creates route-specific `BaseHTTPRequestHandler` subclasses. In `tests/test_stream.py`, `feed_all(chunks)` drives `StreamFilter` end-to-end.

**Location:**
- All fixtures and helper factories are defined inline inside each test file. There is no shared `conftest.py` or `tests/fixtures/` directory.
- Temporary artifacts in legacy root scripts are written to hardcoded folders matching `.gitignore` patterns (`*_out/`, `*_output/`, `test_captures_*/`, `*_user_data/`), e.g., `test_post_body_output_final` in `test_reliability_post_bodies.py`. New tests must use `tempfile` instead.

## Coverage

**Requirements:** None enforced.

**Observed Scope:**
- `gemini_code/`: Good offline unit coverage for `protocol.py`, `tools.py`, `ui.py` (`StreamFilter`), and `agent.py` (`Agent` loop). No unit tests for `auth.py`, `llm.py`, `cli.py`, `session.py`, `prompts.py`, or `config.py`.
- `replay/`: Strong unit + integration + streaming memory coverage via `test_replay_foundation.py` (`RecordingLoader`, `RequestMatcher`, `PageManager`, `SequenceCoordinator`, `NetworkInterceptor`, end-to-end record-and-replay).
- Recorder core (`browser_manager.py`, `network_recorder.py`, `storage.py`, `gui.py`): Targeted offline tests in `test_recorder_unit.py` (6 tests); broad behavior tested via browser-backed root scripts in `run_all.bat`. `resource_classifier.py`, `record_cli.py`, and `replay_cli.py` have no dedicated unit tests.

**View Coverage:**
- Not configured (install `coverage` manually if needed: `coverage run -m unittest discover -s tests && coverage report`).

## Test Types

**Unit Tests:**
- Offline, deterministic, fast, using fakes and `tempfile`:
  - `tests/test_agent_loop.py`, `tests/test_protocol.py`, `tests/test_stream.py`, `tests/test_tools.py` (47 tests, <1s).
  - `test_recorder_unit.py` (6 tests, ~6s — `test_stop_recording_preserves_frame_mapping_while_flushing_pending_pw` waits on the ~5s drain timeout inside `stop_recording()`).
  - Unit classes in `test_replay_foundation.py`: `TestRecordingLoader`, `TestRequestMatcher`, `TestPageManager`, `TestSequenceCoordinator`, `TestNetworkInterceptor`, `TestRequestMatcherAdversarial`.

**Integration Tests:**
- Real Playwright Chromium + in-process `HTTPServer` / `ThreadingHTTPServer` bound to `127.0.0.1`:
  - `test_integration.py`, `test_duplicate_concurrent.py`, `test_advanced_features.py`, `test_websocket.py`, `test_dom_snapshots.py`, `test_navigation_history.py`, `test_interactions.py`, `test_dom_interaction.py`, `test_frame_chain.py`, `test_cross_origin.py`, `test_failed_requests5.py`, `test_registry_stress.py`, `test_reliability_*.py`, `TestReplayIntegration` in `test_replay_foundation.py`, and `test_main_chrome_cdp.py` (untracked).
- Note on port allocation: Most legacy scripts hardcode `127.0.0.1` ports (8080–9500), so they **cannot safely run in parallel**. Known collisions exist: `test_correlation_state_machine.py` and `test_websocket.py` both use `8093`; `test_page_close_leak.py` and `test_large_scale_stress.py` both use `8097`; `test_failed_requests2.py` and `test_failed_requests3.py` both use `9102`. Follow `test_main_chrome_cdp.py` and bind ephemeral port `0` (`HTTPServer(("127.0.0.1", 0), handler)`) in new tests.

**Performance / Stress Tests:**
- `TestRecordingLoaderPerformance.test_large_recording_memory_efficiency` (`test_replay_foundation.py`) uses stdlib `tracemalloc` to stream 100,000 generated JSONL transactions and assert current/peak memory stays under 10 MB.
- `test_registry_stress.py`, `test_large_scale_stress.py` (untracked), and `test_reliability_*.py` stress browser recording under load.

**E2E Tests:**
- Not separated from integration tests; Playwright Chromium tests exercise the full record/replay pipeline end-to-end against local HTTP servers. No live-internet E2E suite or CI workflow exists.

## Common Patterns

**Async Testing (in `tests/test_agent_loop.py`):**
Uses `asyncio.run(...)` directly inside synchronous `unittest.TestCase` methods (not `IsolatedAsyncioTestCase`):
```python
def test_second_turn_does_not_resend_system_prompt(self) -> None:
    import asyncio

    llm = FakeLLM(["One.", "Two."])
    agent = self.make_agent(llm)
    asyncio.run(agent.run_turn("first"))
    asyncio.run(agent.run_turn("second"))
    self.assertIn("<system>", llm.prompts[0])
    self.assertNotIn("<system>", llm.prompts[1])
```

**Error Testing (`test_replay_foundation.py` and `tests/test_tools.py`):**
Uses `self.assertRaises(...)` context manager to inspect structured context or exception fields:
```python
with self.assertRaises(UnexpectedRequest) as cm:
    m.match("http://ex.com/", "GET", page_id="page-002")
self.assertEqual(cm.exception.ctx.get("page_id"), "page-002")
```
```python
with self.assertRaises(NeedsApproval) as ctx:
    self.run_tool("write_file", {"path": "pkg/mod.py", "content": "x = 1\n"}, approved=False)
self.assertIn("pkg/mod.py", ctx.exception.summary)
```

**Run-All Caveat (`run_all.bat`):**
- The first 7 scripts check `if %errorlevel% neq 0 exit /b %errorlevel%` and abort on failure.
- The final 4 `test_reliability_*.py` invocations **do not check `%errorlevel%`** after `echo ALL TESTS PASSED!`, so failures in those 4 scripts will not fail the batch exit code.

---

*Testing analysis: 2026-12-22*
