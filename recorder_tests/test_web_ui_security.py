"""Unit tests for hardened loopback Web UI security controls (WUI-02)."""

from __future__ import annotations

import http.client
import json
import mimetypes
import os
from pathlib import Path
import threading
import pytest

from replay.errors import RecordingCorruption
from session_controller import SessionController
from web_ui.security import (
    ALLOWED_ARTIFACT_SUBDIRS,
    COOKIE_NAME,
    CSP_HEADER_VALUE,
    SecurityPolicy,
    resolve_capture_artifact_path,
    resolve_har_output_path,
    resolve_open_folder_target,
)
from web_ui.server import LocalWebUIServer


def _start_server(tmp_path: Path, *, create_static: bool = True):
    static_dir = tmp_path / "static"
    if create_static:
        static_dir.mkdir(parents=True, exist_ok=True)
        (static_dir / "index.html").write_text("<!doctype html><title>ok</title>", encoding="utf-8")
        (static_dir / "theme.css").write_text(":root{}", encoding="utf-8")
        (static_dir / "app.js").write_text("export const ok = true;\n", encoding="utf-8")
    controller = SessionController()
    server = LocalWebUIServer(("127.0.0.1", 0), controller, static_dir=static_dir)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, controller


def _request(
    port: int,
    method: str,
    path: str,
    *,
    headers: dict | None = None,
    body: bytes | str | None = None,
):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        hdrs = dict(headers or {})
        if isinstance(body, str):
            body = body.encode("utf-8")
        conn.request(method, path, body=body, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, dict(resp.getheaders()), data
    finally:
        conn.close()


def _auth_cookie(server: LocalWebUIServer) -> str:
    port = server.server_address[1]
    payload = json.dumps({"token": server.security.token})
    status, headers, _ = _request(
        port,
        "POST",
        "/api/auth",
        headers={
            "Host": f"127.0.0.1:{port}",
            "Origin": f"http://127.0.0.1:{port}",
            "Sec-Fetch-Site": "same-origin",
            "Content-Type": "application/json",
        },
        body=payload,
    )
    assert status == 200
    set_cookie = headers.get("Set-Cookie") or headers.get("set-cookie") or ""
    assert "HttpOnly" in set_cookie
    assert "SameSite=Strict" in set_cookie
    assert "Path=/" in set_cookie
    return set_cookie.split(";", 1)[0]


def _assert_security_headers(headers: dict) -> None:
    lower = {k.lower(): v for k, v in headers.items()}
    assert lower.get("content-security-policy") == CSP_HEADER_VALUE
    assert lower.get("x-content-type-options") == "nosniff"
    assert lower.get("referrer-policy") == "no-referrer"
    assert lower.get("cache-control") == "no-store"


@pytest.mark.unit
def test_server_socket_hardening(tmp_path: Path) -> None:
    server, thread, _ = _start_server(tmp_path)
    try:
        assert server.server_address[0] == "127.0.0.1"
        assert server.allow_reuse_address is False
        assert server.daemon_threads is True
        assert server.request_queue_size == 64
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.unit
def test_rejects_non_loopback_bind(tmp_path: Path) -> None:
    controller = SessionController()
    with pytest.raises(ValueError):
        LocalWebUIServer(("0.0.0.0", 0), controller, static_dir=tmp_path)


@pytest.mark.unit
def test_auth_cookie_exchange_and_query_token_rejected(tmp_path: Path) -> None:
    server, thread, _ = _start_server(tmp_path)
    port = server.server_address[1]
    base_headers = {"Host": f"127.0.0.1:{port}"}
    try:
        # Unauthenticated /api/state and /api/events return 401.
        st, hdrs, _ = _request(port, "GET", "/api/state", headers=base_headers)
        assert st == 401
        _assert_security_headers(hdrs)

        st, hdrs, _ = _request(port, "GET", "/api/events", headers=base_headers)
        assert st == 401
        _assert_security_headers(hdrs)

        # ?token=<valid> query string auth is rejected.
        st, _, _ = _request(
            port,
            "GET",
            f"/api/state?token={server.security.token}",
            headers=base_headers,
        )
        assert st == 401

        # Wrong token on POST /api/auth returns 401.
        st, _, _ = _request(
            port,
            "POST",
            "/api/auth",
            headers={
                **base_headers,
                "Origin": f"http://127.0.0.1:{port}",
                "Content-Type": "application/json",
            },
            body=json.dumps({"token": "wrong-token"}),
        )
        assert st == 401

        # Right token exchanges for HttpOnly SameSite=Strict cookie.
        cookie = _auth_cookie(server)
        assert cookie.startswith(f"{COOKIE_NAME}=")

        # Authenticated /api/state succeeds with security headers.
        st, hdrs, data = _request(
            port,
            "GET",
            "/api/state",
            headers={**base_headers, "Cookie": cookie},
        )
        assert st == 200
        _assert_security_headers(hdrs)
        body = json.loads(data.decode("utf-8"))
        assert "browser_state" in body
        assert "counters" in body

        # Token never appears in SecurityPolicy repr.
        assert server.security.token not in repr(server.security)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.unit
def test_dns_rebinding_host_check_returns_421(tmp_path: Path) -> None:
    server, thread, _ = _start_server(tmp_path)
    port = server.server_address[1]
    cookie = _auth_cookie(server)
    try:
        for route in ("/", "/static/theme.css", "/api/state"):
            st, hdrs, _ = _request(
                port,
                "GET",
                route,
                headers={"Host": f"evil.example:{port}", "Cookie": cookie},
            )
            assert st == 421, f"Expected 421 for {route}, got {st}"
            _assert_security_headers(hdrs)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.unit
def test_csrf_guards_on_mutations_return_403(tmp_path: Path) -> None:
    server, thread, _ = _start_server(tmp_path)
    port = server.server_address[1]
    cookie = _auth_cookie(server)
    try:
        # Bad Origin
        st, _, _ = _request(
            port,
            "POST",
            "/api/shutdown",
            headers={
                "Host": f"127.0.0.1:{port}",
                "Origin": "http://evil.example",
                "Sec-Fetch-Site": "same-origin",
                "Content-Type": "application/json",
                "Cookie": cookie,
            },
            body="{}",
        )
        assert st == 403

        # Cross-site Sec-Fetch-Site
        st, _, _ = _request(
            port,
            "POST",
            "/api/shutdown",
            headers={
                "Host": f"127.0.0.1:{port}",
                "Origin": f"http://127.0.0.1:{port}",
                "Sec-Fetch-Site": "cross-site",
                "Content-Type": "application/json",
                "Cookie": cookie,
            },
            body="{}",
        )
        assert st == 403

        # Non-JSON Content-Type
        st, _, _ = _request(
            port,
            "POST",
            "/api/shutdown",
            headers={
                "Host": f"127.0.0.1:{port}",
                "Origin": f"http://127.0.0.1:{port}",
                "Sec-Fetch-Site": "same-origin",
                "Content-Type": "text/plain",
                "Cookie": cookie,
            },
            body="{}",
        )
        assert st == 403

        # Ensure server is still running (shutdown was never triggered).
        assert not server.shutdown_event.is_set()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.unit
def test_static_allowlist_and_explicit_js_mime(tmp_path: Path, monkeypatch) -> None:
    server, thread, _ = _start_server(tmp_path)
    port = server.server_address[1]
    base_headers = {"Host": f"127.0.0.1:{port}"}
    monkeypatch.setattr(mimetypes, "guess_type", lambda _path: ("text/plain", None))
    try:
        st, hdrs, _ = _request(port, "GET", "/static/app.js", headers=base_headers)
        assert st == 200
        _assert_security_headers(hdrs)
        lower = {k.lower(): v for k, v in hdrs.items()}
        assert lower["content-type"] == "text/javascript; charset=utf-8"

        for bad in ("/static/../config.py", "/static/%2e%2e/config.py", "/static/unknown.js"):
            st, _, _ = _request(port, "GET", bad, headers=base_headers)
            assert st == 404, f"Expected 404 for {bad}, got {st}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.unit
@pytest.mark.parametrize(
    "bad_rel",
    [
        "../secret.txt",
        "resources/../../secret.txt",
        "resources\\..\\..\\secret.txt",
        "resources/bad\x00name.bin",
        r"C:\Windows\win.ini",
        r"\\host\share\secret.txt",
        "/etc/passwd",
        "manifest.jsonl",
        "session.json",
        "other_dir/file.bin",
        "resources",
        "",
    ],
)
def test_resolve_capture_artifact_path_blocks_traversal(tmp_path: Path, bad_rel: str) -> None:
    capture = tmp_path / "cap"
    (capture / "resources").mkdir(parents=True)
    with pytest.raises((RecordingCorruption, ValueError)):
        resolve_capture_artifact_path(str(capture), bad_rel)


@pytest.mark.unit
def test_resolve_capture_artifact_path_blocks_symlink_escape(tmp_path: Path) -> None:
    capture = tmp_path / "cap"
    res_dir = capture / "resources"
    res_dir.mkdir(parents=True)
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    link = res_dir / "escape.txt"
    try:
        os.symlink(outside, link)
    except OSError as exc:
        pytest.skip(f"OS denied symlink creation: {exc}")

    with pytest.raises(RecordingCorruption):
        resolve_capture_artifact_path(str(capture), "resources/escape.txt")


@pytest.mark.unit
def test_resolve_capture_artifact_path_allows_valid_subdirs(tmp_path: Path) -> None:
    capture = tmp_path / "cap"
    for subdir in ALLOWED_ARTIFACT_SUBDIRS:
        p = capture / subdir / "item.bin"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"ok")
        resolved = Path(resolve_capture_artifact_path(str(capture), f"{subdir}/item.bin"))
        assert resolved == p.resolve()


@pytest.mark.unit
def test_resolve_open_folder_target_containment(tmp_path: Path) -> None:
    out_dir = tmp_path / "captures"
    cap_dir = out_dir / "2026-12-25_01-02-03"
    outside = tmp_path / "outside"
    cap_dir.mkdir(parents=True)
    outside.mkdir()

    assert Path(resolve_open_folder_target(str(out_dir), str(cap_dir))) == cap_dir.resolve()
    assert Path(resolve_open_folder_target(str(out_dir), None)) == out_dir.resolve()

    with pytest.raises(ValueError):
        resolve_open_folder_target(str(out_dir), str(outside))

    link = out_dir / "escape_dir"
    try:
        os.symlink(outside, link, target_is_directory=True)
    except OSError:
        return
    with pytest.raises(ValueError):
        resolve_open_folder_target(str(out_dir), str(link))


@pytest.mark.unit
def test_resolve_har_output_path_sanitizes_and_strips_extension(tmp_path: Path) -> None:
    out_dir = tmp_path / "captures"
    out_dir.mkdir()

    p1 = Path(resolve_har_output_path(str(out_dir), "capture.har"))
    assert p1.name == "capture.har"
    assert p1.parent == out_dir.resolve()

    p2 = Path(resolve_har_output_path(str(out_dir), "CAPTURE.HAR"))
    assert p2.name == "CAPTURE.har"
    assert not p2.name.lower().endswith(".har.har")

    p3 = Path(resolve_har_output_path(str(out_dir), "../evil"))
    assert p3.parent == out_dir.resolve()
    assert p3.name.endswith(".har")
    assert ".." not in p3.name

    p4 = Path(resolve_har_output_path(str(out_dir), "CON"))
    assert p4.parent == out_dir.resolve()
    assert p4.name == "_CON.har"

    p5 = Path(resolve_har_output_path(str(out_dir), "CON.har"))
    assert p5.name == "_CON.har"

    p6 = Path(resolve_har_output_path(str(out_dir), "nested.har.har"))
    assert p6.name == "nested.har"

    with pytest.raises(ValueError):
        resolve_har_output_path(str(out_dir), "bad\x00.har")
