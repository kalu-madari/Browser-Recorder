"""Unit tests for Web UI REST API, Inspector, Settings validation, and SSEHub."""

from __future__ import annotations

import dataclasses
import http.client
import json
from pathlib import Path
import queue
import threading
import pytest

import config as config_mod
from config import AppConfig
from models import CaptureState, ResourceRecord, TransactionState
from session_controller import SessionController
import web_ui.security as security_mod
from web_ui.inspector import ALLOWED_STREAMS, PREVIEW_MAX_BYTES
from web_ui.server import ALL_SETTINGS_FIELDS, LocalWebUIServer, validate_settings_patch
from web_ui.sse import SSEHub


def _create_minimal_v3_capture(tmp_path: Path) -> tuple[Path, Path]:
    output_dir = tmp_path / "captures"
    cap_dir = output_dir / "2026-12-25_10-00-00"
    for sub in (
        "resources",
        "request_bodies",
        "websocket",
        "screenshots",
        "screencast",
        "indexeddb",
        "cache_storage_bodies",
    ):
        (cap_dir / sub).mkdir(parents=True, exist_ok=True)

    session_json = {
        "schema_version": 3,
        "session_id": "test-session",
        "session_status": "OK",
        "stats": {"requests": 2, "failed": 0},
        "runtime_metrics": {"dedup_hits": 1, "dedup_bytes_saved": 128},
    }
    (cap_dir / "session.json").write_text(json.dumps(session_json), encoding="utf-8")

    # Populate all 14 allowlisted JSONL stream files with 1 valid row each.
    for stream_name in ALLOWED_STREAMS:
        row = {"stream": stream_name, "event_id": f"{stream_name}-1", "timestamp": "2026-12-25T10:00:00Z"}
        (cap_dir / f"{stream_name}.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")

    # Small valid PNG bytes (1x1 transparent PNG).
    png_bytes = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\x0bIDATx\x9cc`\x00\x02\x00"
        b"\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    (cap_dir / "screenshots" / "shot1.png").write_bytes(png_bytes)
    (cap_dir / "resources" / "page.html").write_text("<h1>hello</h1>", encoding="utf-8")
    (cap_dir / "resources" / "icon.svg").write_text("<svg onload=alert(1)/>", encoding="utf-8")
    (cap_dir / "resources" / "doc.xhtml").write_text(
        "<html xmlns='http://www.w3.org/1999/xhtml'/>", encoding="utf-8"
    )

    big_bytes = b"A" * (PREVIEW_MAX_BYTES + 256)
    (cap_dir / "resources" / "big.txt").write_bytes(big_bytes)

    return output_dir, cap_dir


def _start_api_server(tmp_path: Path, cfg: AppConfig):
    controller = SessionController(base_cfg=cfg)
    server = LocalWebUIServer(("127.0.0.1", 0), controller, static_dir=tmp_path)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]

    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(
            "POST",
            "/api/auth",
            body=json.dumps({"token": server.security.token}).encode("utf-8"),
            headers={
                "Host": f"127.0.0.1:{port}",
                "Origin": f"http://127.0.0.1:{port}",
                "Content-Type": "application/json",
            },
        )
        resp = conn.getresponse()
        resp.read()
        assert resp.status == 200
        cookie = resp.getheader("Set-Cookie").split(";", 1)[0]
    finally:
        conn.close()

    return server, thread, controller, cookie


def _api_call(
    port: int,
    cookie: str,
    method: str,
    path: str,
    *,
    payload: dict | None = None,
):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        headers = {
            "Host": f"127.0.0.1:{port}",
            "Cookie": cookie,
        }
        body = None
        if method in ("POST", "PUT", "DELETE"):
            headers["Origin"] = f"http://127.0.0.1:{port}"
            headers["Sec-Fetch-Site"] = "same-origin"
            headers["Content-Type"] = "application/json"
            body = json.dumps({} if payload is None else payload).encode("utf-8")
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, data
    finally:
        conn.close()


class _FakeRecorder:
    def __init__(self, state: CaptureState):
        self.state = state


@pytest.mark.unit
def test_settings_validator_covers_exact_51_fields() -> None:
    expected = {f.name for f in dataclasses.fields(AppConfig)}
    assert len(expected) == 51
    assert ALL_SETTINGS_FIELDS == expected


@pytest.mark.unit
def test_all_14_streams_and_unknown_stream_404(tmp_path: Path) -> None:
    out_dir, cap_dir = _create_minimal_v3_capture(tmp_path)
    cfg = AppConfig(output_dir=str(out_dir), headless=False)
    server, thread, controller, cookie = _start_api_server(tmp_path, cfg)
    controller._last_capture_dir = str(cap_dir)
    port = server.server_address[1]
    try:
        assert len(ALLOWED_STREAMS) == 14
        for name in ALLOWED_STREAMS:
            st, _, data = _api_call(port, cookie, "GET", f"/api/streams/{name}?offset=0&limit=50")
            assert st == 200, f"Stream {name} failed with {st}"
            body = json.loads(data.decode("utf-8"))
            assert body["stream"] == name
            assert len(body["items"]) == 1
            assert body["items"][0]["stream"] == name
            assert body["has_more"] is False

        for bad in ("secret", "../manifest", "manifest", "session.json", "foo/bar"):
            st, _, _ = _api_call(port, cookie, "GET", f"/api/streams/{bad}")
            assert st == 404, f"Expected 404 for stream {bad}, got {st}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.unit
def test_transaction_body_pending_truncation_download_and_unredacted(tmp_path: Path) -> None:
    out_dir, cap_dir = _create_minimal_v3_capture(tmp_path)
    cfg = AppConfig(output_dir=str(out_dir), headless=False)
    server, thread, controller, cookie = _start_api_server(tmp_path, cfg)
    controller._last_capture_dir = str(cap_dir)
    port = server.server_address[1]
    try:
        # 1. Unfinalized live response pending -> 202
        t_resp_pending = TransactionState(
            id="t1",
            sequence=1,
            url="https://example.com/live-resp",
            method="GET",
            request_time="2026-12-25T10:00:00Z",
            resource_type="xhr",
            page_id="p1",
            frame_id="f1",
            frame_url="https://example.com/",
            status=200,
            body_status="PENDING",
            finalized=False,
            request_headers={"Authorization": "Bearer live-secret-token-123"},
            response_headers={"Set-Cookie": "sid=supersecret; HttpOnly"},
        )
        controller.ring.upsert("COMPLETED", t_resp_pending)

        st, _, data = _api_call(port, cookie, "GET", "/api/transactions/1")
        assert st == 200
        txn_json = json.loads(data.decode("utf-8"))
        assert txn_json["request_headers"]["Authorization"] == "Bearer live-secret-token-123"
        assert txn_json["response_headers"]["Set-Cookie"] == "sid=supersecret; HttpOnly"

        st, _, data = _api_call(port, cookie, "GET", "/api/transactions/1/body?side=response")
        assert st == 202
        assert json.loads(data.decode("utf-8"))["status"] == "pending"

        # 2. Unfinalized live request whose post_data_file is not yet on disk -> 202
        t_req_pending = TransactionState(
            id="t2",
            sequence=2,
            url="https://example.com/live-req",
            method="POST",
            request_headers={},
            request_time="2026-12-25T10:00:00Z",
            resource_type="xhr",
            page_id="p1",
            frame_id="f1",
            frame_url="https://example.com/",
            status=200,
            post_data_file="request_bodies/pending_req.bin",
            request_body_status=None,
            finalized=False,
        )
        controller.ring.upsert("STARTED", t_req_pending)
        st, _, data = _api_call(port, cookie, "GET", "/api/transactions/2/body?side=request")
        assert st == 202
        assert json.loads(data.decode("utf-8"))["status"] == "pending"

        # 3. Large >1 MiB response preview truncated, download=1 returns full bytes
        big_len = PREVIEW_MAX_BYTES + 256
        t_big = TransactionState(
            id="t3",
            sequence=3,
            url="https://example.com/big.txt",
            method="GET",
            request_headers={},
            request_time="2026-12-25T10:00:00Z",
            resource_type="document",
            page_id="p1",
            frame_id="f1",
            frame_url="https://example.com/",
            status=200,
            content_type="text/plain; charset=utf-8",
            body_status="SAVED",
            finalized=True,
            resource=ResourceRecord(
                file_path="resources/big.txt",
                size=big_len,
                sha256="abc",
                mime_type="text/plain; charset=utf-8",
                extension=".txt",
            ),
        )
        controller.ring.upsert("COMPLETED", t_big)

        st, _, data = _api_call(port, cookie, "GET", "/api/transactions/3/body?side=response")
        assert st == 200
        preview = json.loads(data.decode("utf-8"))
        assert preview["truncated"] is True
        assert preview["total_bytes"] == big_len
        assert preview["preview_bytes"] == PREVIEW_MAX_BYTES
        assert len(preview["text"]) == PREVIEW_MAX_BYTES

        st, hdrs, raw = _api_call(port, cookie, "GET", "/api/transactions/3/body?side=response&download=1")
        assert st == 200
        assert len(raw) == big_len
        assert "attachment" in hdrs.get("content-disposition", "")

        # 4. SKIPPED_DISABLED request body returns honest unavailable JSON with sha256
        t_req_disabled = TransactionState(
            id="t4",
            sequence=4,
            url="https://example.com/submit",
            method="POST",
            request_headers={},
            request_time="2026-12-25T10:00:00Z",
            resource_type="xhr",
            page_id="p1",
            frame_id="f1",
            frame_url="https://example.com/",
            status=200,
            finalized=True,
            post_data_file=None,
            request_body_status="SKIPPED_DISABLED",
            post_data_sha256="deadbeef" * 8,
        )
        controller.ring.upsert("COMPLETED", t_req_disabled)
        st, _, data = _api_call(port, cookie, "GET", "/api/transactions/4/body?side=request")
        assert st == 200
        unavail = json.loads(data.decode("utf-8"))
        assert unavail["status"] == "unavailable"
        assert unavail["body_status"] == "SKIPPED_DISABLED"
        assert unavail["post_data_sha256"] == "deadbeef" * 8
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.unit
def test_artifact_inline_raster_vs_active_attachment_and_traversal(tmp_path: Path) -> None:
    out_dir, cap_dir = _create_minimal_v3_capture(tmp_path)
    cfg = AppConfig(output_dir=str(out_dir), headless=False)
    server, thread, controller, cookie = _start_api_server(tmp_path, cfg)
    controller._last_capture_dir = str(cap_dir)
    port = server.server_address[1]
    try:
        # Raster PNG served inline
        st, hdrs, raw = _api_call(port, cookie, "GET", "/api/artifact?path=screenshots/shot1.png")
        assert st == 200
        assert hdrs["content-type"] == "image/png"
        assert "content-disposition" not in hdrs
        assert raw.startswith(b"\x89PNG")

        # Active non-raster documents forced to attachment
        for rel, expected_mime in (
            ("resources/page.html", "text/html; charset=utf-8"),
            ("resources/icon.svg", "image/svg+xml"),
            ("resources/doc.xhtml", "application/xhtml+xml; charset=utf-8"),
        ):
            st, hdrs, _ = _api_call(port, cookie, "GET", f"/api/artifact?path={rel}")
            assert st == 200
            assert hdrs["content-type"] == expected_mime
            assert hdrs.get("content-disposition", "").startswith("attachment;")

        # Traversal and disallowed subdirs blocked
        for bad in ("../session.json", "manifest.jsonl", "resources/../../secret"):
            st, _, _ = _api_call(port, cookie, "GET", f"/api/artifact?path={bad}")
            assert st == 403, f"Expected 403 for {bad}, got {st}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.unit
def test_settings_validation_and_409_while_recording_without_global_mutation(tmp_path: Path) -> None:
    out_dir, _ = _create_minimal_v3_capture(tmp_path)
    orig_global_dedup = config_mod.config.enable_dedup
    orig_global_quality = config_mod.config.screencast_quality
    cfg = AppConfig(output_dir=str(out_dir), headless=False)
    server, thread, controller, cookie = _start_api_server(tmp_path, cfg)
    port = server.server_address[1]
    try:
        # GET /api/settings returns all 51 fields + editable
        st, _, data = _api_call(port, cookie, "GET", "/api/settings")
        assert st == 200
        res = json.loads(data.decode("utf-8"))
        assert res["editable"] is True
        assert set(res["settings"].keys()) == ALL_SETTINGS_FIELDS

        # Valid patch including enable_dedup succeeds without touching global config.config
        st, _, data = _api_call(
            port,
            cookie,
            "PUT",
            "/api/settings",
            payload={
                "enable_dedup": not orig_global_dedup,
                "screencast_quality": 85,
                "dialog_policy": "dismiss",
            },
        )
        assert st == 200
        updated = json.loads(data.decode("utf-8"))["settings"]
        assert updated["enable_dedup"] is (not orig_global_dedup)
        assert updated["screencast_quality"] == 85
        assert updated["dialog_policy"] == "dismiss"
        assert config_mod.config.enable_dedup is orig_global_dedup
        assert config_mod.config.screencast_quality == orig_global_quality

        # Invalid patches rejected with 400
        for bad_patch in (
            {"unknown_flag": True},
            {"max_screenshots": True},          # bool-as-int
            {"screencast_quality": 101},        # out of range
            {"screenshot_interval_ms": 50},     # below 100
            {"dialog_policy": "bogus"},         # bad enum
            {"headless": True},                 # cannot set headless in Web UI
            {"max_persist_queue_items": 0},     # below 1
        ):
            st, _, _ = _api_call(port, cookie, "PUT", "/api/settings", payload=bad_patch)
            assert st == 400, f"Expected 400 for {bad_patch}, got {st}"

        # While recording, PUT /api/settings returns 409 Conflict
        controller.recorder = _FakeRecorder(CaptureState.RECORDING)
        st, _, _ = _api_call(
            port, cookie, "PUT", "/api/settings", payload={"enable_dedup": True}
        )
        assert st == 409
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.unit
def test_open_folder_rejects_client_path_and_uses_server_dir(tmp_path: Path, monkeypatch) -> None:
    out_dir, cap_dir = _create_minimal_v3_capture(tmp_path)
    cfg = AppConfig(output_dir=str(out_dir), headless=False)
    server, thread, controller, cookie = _start_api_server(tmp_path, cfg)
    controller._last_capture_dir = str(cap_dir)
    port = server.server_address[1]
    opened: list[str] = []
    monkeypatch.setattr(security_mod, "open_directory_in_os", lambda p: opened.append(p))
    try:
        st, _, _ = _api_call(
            port, cookie, "POST", "/api/session/open-folder", payload={"path": r"C:\Windows"}
        )
        assert st == 400
        assert opened == []

        st, _, data = _api_call(
            port, cookie, "POST", "/api/session/open-folder", payload={}
        )
        assert st == 200
        assert opened == [str(cap_dir.resolve())]
        assert json.loads(data.decode("utf-8"))["opened"] == str(cap_dir.resolve())
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.unit
def test_sse_hub_drop_oldest_and_resync() -> None:
    hub = SSEHub(max_queue_size=512)
    q = hub.subscribe()
    assert hub.client_count() == 1

    for i in range(600):
        hub.publish("txn", {"seq": i})

    items = []
    while True:
        try:
            items.append(q.get_nowait())
        except queue.Empty:
            break

    assert len(items) == 512
    assert items[-1] == ("resync", "{}")
    # Confirm earliest items were dropped (seq 0 is gone)
    seqs = [json.loads(data)["seq"] for ev, data in items if ev == "txn"]
    assert 0 not in seqs

    hub.unsubscribe(q)
    assert hub.client_count() == 0
    # Publishing after unsubscribe is a clean no-op
    hub.publish("stats", {"requests": 600})
    assert q.empty()
