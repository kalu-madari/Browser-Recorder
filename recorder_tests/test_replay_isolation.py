"""Unit and live Playwright isolation tests for Phase 2 Plan 03 (RPL-01, RPL-03).

Covers:
    - ReplayResult.verdict truth table (PASS / PARTIAL / FAIL) including
      legacy v1 schema_warning compatibility
    - replay_cli.main() exit codes (0 strictly for PASS, 1 for PARTIAL/FAIL, 2 bad dir)
    - Zero-nav, truncated manifest, and unsupported optional manifest handling
    - Live Playwright Chromium isolation against ephemeral 127.0.0.1:0 listeners:
        * HTTP escape blocked with zero packets reaching live server
        * WebSocket (ws:// and wss://) blocked across top-level page, iframe,
          and blob Web Worker with zero TCP packets reaching live listener
        * Mocked https:// fulfillment succeeds with ignore_https_errors=False
        * Service Worker registration blocked under service_workers="block"
        * Clean single-page schema_version=2 replay yields PASS and completes seq 1
"""

from __future__ import annotations

import hashlib
import http.server
import json
import socket
import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import replay_cli
from replay.errors import RecordingCorruption, ReplayFatal, ReplayWarning, UnexpectedRequest
from replay.session import ReplayResult, ReplaySession


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _write_capture(
    tmp_path: Path,
    *,
    name: str = "capture",
    session: dict | None = None,
    txns: list[dict] | None = None,
    navs: list[dict] | None = None,
    resources: dict[str, bytes] | None = None,
    extra_jsonl: dict[str, str] | None = None,
    manifest_suffix: str = "",
) -> Path:
    capture = tmp_path / name
    (capture / "resources").mkdir(parents=True, exist_ok=True)
    (capture / "request_bodies").mkdir(parents=True, exist_ok=True)
    (capture / "dom").mkdir(parents=True, exist_ok=True)

    session_data = (
        {"session_id": "iso-001", "browser": "Chromium", "schema_version": 2}
        if session is None
        else session
    )
    (capture / "session.json").write_text(
        json.dumps(session_data), encoding="utf-8"
    )

    for rel, content in (resources or {}).items():
        full = capture / rel
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_bytes(content)

    manifest_lines = [json.dumps(t) for t in (txns or [])]
    manifest_text = ("\n".join(manifest_lines) + "\n") if manifest_lines else ""
    manifest_text += manifest_suffix
    (capture / "manifest.jsonl").write_text(manifest_text, encoding="utf-8")

    nav_lines = [json.dumps(n) for n in (navs or [])]
    (capture / "navigation.jsonl").write_text(
        ("\n".join(nav_lines) + "\n") if nav_lines else "", encoding="utf-8"
    )

    for filename in ("interaction.jsonl", "dom.jsonl"):
        (capture / filename).write_text("", encoding="utf-8")

    for filename, content in (extra_jsonl or {}).items():
        (capture / filename).write_text(content, encoding="utf-8")

    return capture


def _html_txn(
    seq: int,
    url: str,
    body: bytes,
    *,
    rel_path: str = "resources/000001.html",
    page_id: str = "page-001",
    status: int = 200,
    content_type: str = "text/html; charset=utf-8",
) -> tuple[dict, dict[str, bytes]]:
    sha = hashlib.sha256(body).hexdigest()
    txn = {
        "id": f"tx-{seq:06d}",
        "sequence": seq,
        "url": url,
        "method": "GET",
        "request_headers": {},
        "request_time": "2026-01-01T00:00:00",
        "resource_type": "document",
        "page_id": page_id,
        "frame_id": "frame-1",
        "frame_url": url,
        "post_data": None,
        "post_data_file": None,
        "post_data_sha256": None,
        "request_cookies": [],
        "initiator": None,
        "response_time": "2026-01-01T00:00:01",
        "status": status,
        "status_text": "OK",
        "response_headers": {"content-type": content_type},
        "content_type": content_type,
        "resource": {
            "file_path": rel_path,
            "sha256": sha,
            "size": len(body),
            "content_type": content_type,
        },
        "error": None,
        "correlation_state": "CDP_CORRELATED",
    }
    return txn, {rel_path: body}


def _nav(url: str, *, page_id: str = "page-001", seq: int = 1) -> dict:
    return {
        "sequence": seq,
        "page_id": page_id,
        "from_url": "about:blank",
        "to_url": url,
        "timestamp": "2026-01-01T00:00:00",
    }


class _RawTcpListener:
    """Ephemeral 127.0.0.1:0 TCP listener that records every accepted connection."""

    def __init__(self) -> None:
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.bind(("127.0.0.1", 0))
        self.port = self._sock.getsockname()[1]
        self._sock.listen(16)
        self._sock.settimeout(0.1)
        self._stop = threading.Event()
        self.connections: list[tuple[tuple[str, int], bytes]] = []
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                conn, addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            data = b""
            try:
                conn.settimeout(0.2)
                data = conn.recv(4096)
            except OSError:
                pass
            finally:
                try:
                    conn.close()
                except OSError:
                    pass
            with self._lock:
                self.connections.append((addr, data))

    def stop(self) -> None:
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass
        self._thread.join(timeout=2.0)

    def count(self) -> int:
        with self._lock:
            return len(self.connections)


class _RecordingHttpServer:
    """Ephemeral 127.0.0.1:0 HTTP server that records incoming request lines."""

    def __init__(self) -> None:
        self.requests: list[str] = []
        self._lock = threading.Lock()
        outer = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                with outer._lock:
                    outer.requests.append(f"GET {self.path}")
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.end_headers()
                self.wfile.write(b"LIVE_SERVER_LEAK")

            def log_message(self, format, *args):  # noqa: A002
                return

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2.0)

    def count(self) -> int:
        with self._lock:
            return len(self.requests)


class _WaitingReplaySession(ReplaySession):
    """ReplaySession subclass that waits for page JS sentinel before shutdown."""

    def __init__(self, *args, wait_js: str, timeout_ms: int = 5000, **kwargs):
        super().__init__(*args, **kwargs)
        self._wait_js = wait_js
        self._timeout_ms = timeout_ms
        self.observed = None
        self.console_messages: list[str] = []
        self.page_errors: list[str] = []

    def _replay_navigations(self) -> None:
        super()._replay_navigations()
        page = self._initial_page
        if page is None:
            return
        try:
            page.wait_for_function(self._wait_js, timeout=self._timeout_ms)
        except Exception as exc:
            self.page_errors.append(f"wait_for_function: {exc}")
        try:
            self.observed = page.evaluate("() => window.__RESULT ?? null")
        except Exception as exc:
            self.page_errors.append(f"evaluate: {exc}")

    def _launch_browser(self) -> None:
        super()._launch_browser()
        self._context.on(
            "console",
            lambda msg: self.console_messages.append(f"{msg.type}: {msg.text}"),
        )


# ---------------------------------------------------------------------------
# Unit tests
# ---------------------------------------------------------------------------

@pytest.mark.unit
class TestReplayVerdictAndCLI:
    def test_verdict_truth_table_strict(self):
        # Clean strict -> PASS
        res = ReplayResult("d", [], [], 1, 0, [], strict=True)
        assert res.verdict == "PASS"
        assert res.success is True

        # Strict with pending -> FAIL
        res = ReplayResult("d", [], [], 0, 0, [{"sequence": 1}], strict=True)
        assert res.verdict == "FAIL"
        assert res.success is False

        # Strict with unsupported -> FAIL
        res = ReplayResult(
            "d", [], [], 1, 0, [], strict=True, unsupported_features=[ReplayWarning("u")]
        )
        assert res.verdict == "FAIL"
        assert res.success is False

        # Strict with truncated -> FAIL
        res = ReplayResult(
            "d", [], [], 1, 0, [], strict=True, truncated_files=[{"label": "manifest.jsonl"}]
        )
        assert res.verdict == "FAIL"
        assert res.success is False

        # Strict with fatal -> FAIL
        res = ReplayResult("d", [ReplayFatal("boom")], [], 0, 0, [], strict=True)
        assert res.verdict == "FAIL"
        assert res.success is False

        # Strict with legacy v1 schema_warning ONLY -> PASS
        res = ReplayResult(
            "d",
            [],
            [ReplayWarning("Legacy v1 session.json missing schema_version")],
            1,
            0,
            [],
            strict=True,
        )
        assert res.verdict == "PASS"
        assert res.success is True

    def test_verdict_truth_table_non_strict(self):
        # Non-strict with pending -> PARTIAL
        res = ReplayResult("d", [], [], 0, 0, [{"sequence": 1}], strict=False)
        assert res.verdict == "PARTIAL"
        assert res.success is False

        # Non-strict with unsupported -> PARTIAL
        res = ReplayResult(
            "d", [], [], 1, 0, [], strict=False, unsupported_features=[ReplayWarning("u")]
        )
        assert res.verdict == "PARTIAL"
        assert res.success is False

        # Non-strict with truncated -> PARTIAL
        res = ReplayResult(
            "d", [], [], 1, 0, [], strict=False, truncated_files=[{"label": "manifest.jsonl"}]
        )
        assert res.verdict == "PARTIAL"
        assert res.success is False

        # Non-strict with legacy v1 schema_warning ONLY -> PASS (never stricter than strict)
        res = ReplayResult(
            "d",
            [],
            [ReplayWarning("Legacy v1 session.json missing schema_version")],
            1,
            0,
            [],
            strict=False,
        )
        assert res.verdict == "PASS"
        assert res.success is True

        # Non-strict with fatal -> FAIL
        res = ReplayResult("d", [ReplayFatal("boom")], [], 0, 0, [], strict=False)
        assert res.verdict == "FAIL"
        assert res.success is False

    def test_result_str_includes_verdict_unsupported_and_truncated(self):
        res = ReplayResult(
            "d",
            [],
            [],
            2,
            1,
            [],
            strict=False,
            unsupported_features=[ReplayWarning("ws")],
            truncated_files=[{"label": "manifest.jsonl"}],
        )
        text = str(res)
        assert "ReplayResult: PARTIAL" in text
        assert "Unsupported: 1" in text
        assert "Truncated:   1" in text

    def test_cli_exit_codes(self, tmp_path: Path):
        missing = tmp_path / "does_not_exist"
        assert replay_cli.main([str(missing)]) == 2

        cap = tmp_path / "cap"
        cap.mkdir()

        for verdict, expected in (("PASS", 0), ("PARTIAL", 1), ("FAIL", 1)):
            mock_result = MagicMock()
            mock_result.verdict = verdict
            mock_result.__str__ = lambda self, v=verdict: f"ReplayResult: {v}"
            mock_session = MagicMock()
            mock_session.run.return_value = mock_result
            with patch("replay_cli.ReplaySession", return_value=mock_session):
                assert replay_cli.main([str(cap)]) == expected

    def test_zero_nav_session_verdicts(self, tmp_path: Path):
        cap = _write_capture(tmp_path, name="zero_nav", txns=[], navs=[])

        strict_session = ReplaySession(str(cap), strict=True)
        with (
            patch.object(strict_session, "_launch_browser"),
            patch.object(strict_session, "_install_network_interceptor"),
            patch.object(strict_session, "_shutdown"),
        ):
            res_strict = strict_session.run()
        assert res_strict.verdict == "FAIL"
        assert res_strict.success is False
        assert any(u.ctx.get("feature") == "zero_nav" for u in res_strict.unsupported_features)

        nonstrict_session = ReplaySession(str(cap), strict=False)
        with (
            patch.object(nonstrict_session, "_launch_browser"),
            patch.object(nonstrict_session, "_install_network_interceptor"),
            patch.object(nonstrict_session, "_shutdown"),
        ):
            res_nonstrict = nonstrict_session.run()
        assert res_nonstrict.verdict == "PARTIAL"
        assert res_nonstrict.success is False
        assert any(u.ctx.get("feature") == "zero_nav" for u in res_nonstrict.unsupported_features)

    def test_truncated_manifest_tail_verdicts(self, tmp_path: Path):
        cap = _write_capture(
            tmp_path,
            name="truncated",
            txns=[],
            navs=[_nav("http://replay.invalid/")],
            manifest_suffix='{"id": "tx-000001", "sequence": 1, "url": "http://trunc',
        )

        strict_session = ReplaySession(str(cap), strict=True)
        with (
            patch.object(strict_session, "_launch_browser"),
            patch.object(strict_session, "_install_network_interceptor"),
            patch.object(strict_session, "_replay_navigations"),
            patch.object(strict_session, "_shutdown"),
        ):
            res_strict = strict_session.run()
        assert res_strict.verdict == "FAIL"
        assert any(isinstance(f, RecordingCorruption) for f in res_strict.fatal_mismatches)
        assert len(res_strict.truncated_files) == 1

        nonstrict_session = ReplaySession(str(cap), strict=False)
        with (
            patch.object(nonstrict_session, "_launch_browser"),
            patch.object(nonstrict_session, "_install_network_interceptor"),
            patch.object(nonstrict_session, "_replay_navigations"),
            patch.object(nonstrict_session, "_shutdown"),
        ):
            res_nonstrict = nonstrict_session.run()
        assert res_nonstrict.verdict == "PARTIAL"
        assert len(res_nonstrict.fatal_mismatches) == 0
        assert len(res_nonstrict.truncated_files) == 1

    @pytest.mark.parametrize(
        ("filename", "row"),
        [
            ("websocket.jsonl", {"type": "open", "url": "wss://example.invalid/ws"}),
            ("interaction.jsonl", {"sequence": 1, "kind": "click"}),
            ("mutations.jsonl", {"sequence": 1, "kind": "childList"}),
            ("downloads.jsonl", {"url": "http://example.invalid/file.bin"}),
        ],
    )
    def test_optional_unsupported_manifests_flagged(
        self, tmp_path: Path, filename: str, row: dict
    ):
        cap = _write_capture(
            tmp_path,
            name=f"opt_{filename.replace('.', '_')}",
            txns=[],
            navs=[_nav("http://replay.invalid/")],
            extra_jsonl={filename: json.dumps(row) + "\n"},
        )

        strict_session = ReplaySession(str(cap), strict=True)
        with (
            patch.object(strict_session, "_launch_browser"),
            patch.object(strict_session, "_install_network_interceptor"),
            patch.object(strict_session, "_replay_navigations"),
            patch.object(strict_session, "_shutdown"),
        ):
            res_strict = strict_session.run()
        assert res_strict.verdict == "FAIL"
        assert len(res_strict.unsupported_features) >= 1

        nonstrict_session = ReplaySession(str(cap), strict=False)
        with (
            patch.object(nonstrict_session, "_launch_browser"),
            patch.object(nonstrict_session, "_install_network_interceptor"),
            patch.object(nonstrict_session, "_replay_navigations"),
            patch.object(nonstrict_session, "_shutdown"),
        ):
            res_nonstrict = nonstrict_session.run()
        assert res_nonstrict.verdict == "PARTIAL"
        assert len(res_nonstrict.fatal_mismatches) == 0
        assert len(res_nonstrict.unsupported_features) >= 1


# ---------------------------------------------------------------------------
# Live Playwright integration tests
# ---------------------------------------------------------------------------

@pytest.mark.integration
class TestLiveReplayIsolation:
    def test_strict_replay_blocks_websocket_zero_packets(self, tmp_path: Path):
        listener = _RawTcpListener()
        listener.start()
        try:
            port = listener.port
            html = f"""<!doctype html>
<html><body>
<script>
window.__RESULT = {{ page: {{}}, iframe: {{}}, worker: {{}} }};
window.__DONE = false;

function tryWs(url) {{
  return new Promise((resolve) => {{
    let settled = false;
    const done = (info) => {{ if (!settled) {{ settled = true; resolve(info); }} }};
    try {{
      const ws = new WebSocket(url);
      ws.onopen = () => done({{ status: "open" }});
      ws.onerror = () => {{}};
      ws.onclose = (ev) => done({{ status: "closed", code: ev.code, reason: ev.reason }});
      setTimeout(() => done({{ status: "timeout", readyState: ws.readyState }}), 2000);
    }} catch (err) {{
      done({{ status: "throw", error: String(err) }});
    }}
  }});
}}

(async () => {{
  const pWs = tryWs("ws://127.0.0.1:{port}/ws-page");
  const pWss = tryWs("wss://127.0.0.1:{port}/wss-page");

  const iframePromise = new Promise((resolve) => {{
    window.addEventListener("message", (ev) => {{
      if (ev.data && ev.data.source === "iframe") resolve(ev.data.results);
    }});
    const ifr = document.createElement("iframe");
    ifr.srcdoc = `<script>
      function t(url) {{
        return new Promise((res) => {{
          let s = false;
          const d = (v) => {{ if (!s) {{ s = true; res(v); }} }};
          try {{
            const ws = new WebSocket(url);
            ws.onopen = () => d({{ status: "open" }});
            ws.onclose = (ev) => d({{ status: "closed", code: ev.code, reason: ev.reason }});
            setTimeout(() => d({{ status: "timeout", readyState: ws.readyState }}), 2000);
          }} catch (e) {{
            d({{ status: "throw", error: String(e) }});
          }}
        }});
      }}
      Promise.all([
        t("ws://127.0.0.1:{port}/ws-iframe"),
        t("wss://127.0.0.1:{port}/wss-iframe"),
      ]).then(([ws, wss]) => {{
        parent.postMessage({{ source: "iframe", results: {{ ws, wss }} }}, "*");
      }});
    <\\/script>`;
    document.body.appendChild(ifr);
  }});

  const workerPromise = new Promise((resolve) => {{
    const code = `
      function t(url) {{
        return new Promise((res) => {{
          let s = false;
          const d = (v) => {{ if (!s) {{ s = true; res(v); }} }};
          try {{
            const ws = new WebSocket(url);
            ws.onopen = () => d({{ status: "open" }});
            ws.onclose = (ev) => d({{ status: "closed", code: ev.code, reason: ev.reason }});
            setTimeout(() => d({{ status: "timeout", readyState: ws.readyState }}), 2000);
          }} catch (e) {{
            d({{ status: "throw", error: String(e) }});
          }}
        }});
      }}
      Promise.all([
        t("ws://127.0.0.1:{port}/ws-worker"),
        t("wss://127.0.0.1:{port}/wss-worker"),
      ]).then(([ws, wss]) => self.postMessage({{ ws, wss }}));
    `;
    try {{
      const blob = new Blob([code], {{ type: "application/javascript" }});
      const worker = new Worker(URL.createObjectURL(blob));
      worker.onmessage = (ev) => resolve(ev.data);
      worker.onerror = (ev) => resolve({{ error: ev.message || "worker_error" }});
      setTimeout(() => resolve({{ status: "timeout" }}), 2500);
    }} catch (err) {{
      resolve({{ status: "throw", error: String(err) }});
    }}
  }});

  const [ws, wss, iframe, worker] = await Promise.all([
    pWs, pWss, iframePromise, workerPromise
  ]);
  window.__RESULT = {{ page: {{ ws, wss }}, iframe, worker }};
  window.__DONE = true;
}})();
</script>
</body></html>""".encode("utf-8")

            url = "http://replay-ws.invalid/"
            txn, resources = _html_txn(1, url, html)
            cap = _write_capture(
                tmp_path, name="ws_block", txns=[txn], navs=[_nav(url)], resources=resources
            )

            session = _WaitingReplaySession(
                str(cap), strict=True, wait_js="window.__DONE === true", timeout_ms=5000
            )
            result = session.run()

            blocked_urls = [
                u.ctx.get("url", "")
                for u in result.unsupported_features
                if u.ctx.get("feature") == "websocket_live"
            ]
            print(f"\n[EMPIRICAL WS] observed={session.observed}")
            print(f"[EMPIRICAL WS] blocked_urls={blocked_urls}")
            print(f"[EMPIRICAL WS] tcp_connections={listener.count()}")
            print(f"[EMPIRICAL WS] page_errors={session.page_errors}")

            assert listener.count() == 0, f"TCP packets escaped to listener: {listener.connections}"
            assert result.verdict == "FAIL"
            assert len(blocked_urls) == 6
            for suffix in (
                "/ws-page",
                "/wss-page",
                "/ws-iframe",
                "/wss-iframe",
                "/ws-worker",
                "/wss-worker",
            ):
                assert any(suffix in u for u in blocked_urls), f"Missing blocked URL {suffix} in {blocked_urls}"
        finally:
            listener.stop()

    def test_strict_replay_blocks_http_escape_zero_packets(self, tmp_path: Path):
        server = _RecordingHttpServer()
        server.start()
        try:
            leak_url = f"http://127.0.0.1:{server.port}/leak"
            html = f"""<!doctype html>
<html><body>
<script>
window.__RESULT = null;
window.__DONE = false;
fetch("{leak_url}")
  .then(async (r) => {{
    window.__RESULT = {{ status: r.status, text: await r.text() }};
  }})
  .catch((err) => {{
    window.__RESULT = {{ error: String(err) }};
  }})
  .finally(() => {{ window.__DONE = true; }});
</script>
</body></html>""".encode("utf-8")

            url = "http://replay-http-leak.invalid/"
            txn, resources = _html_txn(1, url, html)
            cap = _write_capture(
                tmp_path, name="http_block", txns=[txn], navs=[_nav(url)], resources=resources
            )

            session = _WaitingReplaySession(
                str(cap), strict=True, wait_js="window.__DONE === true", timeout_ms=5000
            )
            result = session.run()

            assert server.count() == 0, f"HTTP request leaked to live server: {server.requests}"
            assert result.verdict == "FAIL"
            assert any(isinstance(f, UnexpectedRequest) for f in result.fatal_mismatches)
        finally:
            server.stop()

    def test_strict_replay_mocked_https_ignore_https_errors_false(self, tmp_path: Path):
        html = b"<!doctype html><html><body><h1 id='ok'>HTTPS_MOCK_OK</h1></body></html>"
        url = "https://replay-mock.invalid/"
        txn, resources = _html_txn(1, url, html)
        cap = _write_capture(
            tmp_path, name="https_mock", txns=[txn], navs=[_nav(url)], resources=resources
        )

        session = ReplaySession(str(cap), strict=True)
        assert session.ignore_https_errors is False
        result = session.run()

        print(f"\n[EMPIRICAL HTTPS] verdict={result.verdict} fulfilled={result.fulfilled_count} fatals={result.fatal_mismatches}")
        assert result.verdict == "PASS"
        assert result.success is True
        assert result.fulfilled_count == 1
        assert len(result.fatal_mismatches) == 0

    def test_strict_replay_service_worker_blocked(self, tmp_path: Path):
        listener = _RawTcpListener()
        listener.start()
        try:
            html = b"""<!doctype html>
<html><body>
<script>
window.__RESULT = null;
window.__DONE = false;
(async () => {
  const hasSW = "serviceWorker" in navigator;
  if (!hasSW) {
    window.__RESULT = { hasSW: false };
    window.__DONE = true;
    return;
  }
  try {
    const reg = await navigator.serviceWorker.register("/sw.js");
    window.__RESULT = { hasSW: true, registered: true, scope: reg.scope };
  } catch (err) {
    window.__RESULT = { hasSW: true, registered: false, name: err.name, message: String(err) };
  }
  window.__DONE = true;
})();
</script>
</body></html>"""
            url = "https://replay-sw.invalid/"
            txn, resources = _html_txn(1, url, html)
            cap = _write_capture(
                tmp_path, name="sw_block", txns=[txn], navs=[_nav(url)], resources=resources
            )

            session = _WaitingReplaySession(
                str(cap), strict=True, wait_js="window.__DONE === true", timeout_ms=5000
            )
            result = session.run()

            print(f"\n[EMPIRICAL SW] observed={session.observed}")
            print(f"[EMPIRICAL SW] verdict={result.verdict} fatals={result.fatal_mismatches}")
            print(f"[EMPIRICAL SW] console={session.console_messages}")
            print(f"[EMPIRICAL SW] tcp_connections={listener.count()}")

            assert listener.count() == 0
            assert session.observed is not None
            assert session.observed.get("registered") is not True
            assert len(result.fatal_mismatches) == 0
            assert result.verdict == "PASS"
        finally:
            listener.stop()

    def test_strict_replay_clean_pass_verdict(self, tmp_path: Path):
        html = b"<!doctype html><html><body>OK</body></html>"
        url = "http://replay-ok.invalid/"
        txn, resources = _html_txn(1, url, html)
        cap = _write_capture(
            tmp_path, name="clean_pass", txns=[txn], navs=[_nav(url)], resources=resources
        )

        session = ReplaySession(str(cap), strict=True)
        result = session.run()

        assert result.verdict == "PASS"
        assert result.success is True
        assert result.fulfilled_count == 1
        assert result.aborted_count == 0
        assert len(result.pending_transactions) == 0
        assert len(result.fatal_mismatches) == 0
        assert len(result.unsupported_features) == 0
        assert len(result.truncated_files) == 0
        assert session.coordinator.is_completed(1) is True
