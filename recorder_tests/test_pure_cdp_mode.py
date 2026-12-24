"""Tests for zero-Runtime.enable pure-CDP attach mode (main_chrome_cdp)."""

from __future__ import annotations

import base64
import hashlib
import json
import queue
import threading
import time
from pathlib import Path
from typing import Any, Dict, List

import pytest
from websockets.exceptions import ConnectionClosed
from websockets.sync.server import serve as ws_serve

import browser_manager as bm_mod
import record_cli
from config import AppConfig
from network_recorder import NetworkRecorder
from pure_cdp_client import PureCDPClient
from storage import StorageManager


@pytest.mark.unit
def test_pure_cdp_forbids_runtime_log_and_debugger_methods(tmp_path: Path) -> None:
    storage = StorageManager(str(tmp_path / "captures"), cfg=AppConfig(output_dir=str(tmp_path / "captures")))
    recorder = NetworkRecorder(storage, None, cfg=storage.cfg)
    client = PureCDPClient("ws://127.0.0.1:1/devtools/browser", recorder, storage.cfg)
    for forbidden in (
        "Runtime.enable",
        "Runtime.evaluate",
        "Runtime.addBinding",
        "Log.enable",
        "Debugger.enable",
    ):
        with pytest.raises(RuntimeError, match="forbids"):
            client._assert_method_allowed(forbidden)
    for allowed in ("Network.enable", "Page.enable", "Target.setAutoAttach", "Storage.getCookies"):
        client._assert_method_allowed(allowed)


@pytest.mark.unit
def test_browser_manager_apply_capabilities_pure_cdp(tmp_path: Path) -> None:
    cap_dir = tmp_path / "captures"
    cfg = AppConfig(output_dir=str(cap_dir), enable_dom_snapshots=True)
    storage = StorageManager(str(cap_dir), cfg=cfg)
    recorder = NetworkRecorder(storage, queue.Queue(), cfg=cfg)
    bm = bm_mod.BrowserManager(
        recorder,
        queue.Queue(),
        browser_mode="main_chrome_cdp",
        cfg=cfg,
    )
    bm.apply_capabilities(storage)
    expected_pure_cdp = {
        "downloads": "unsupported_pure_cdp",
        "shadow_dom": "disabled_pure_cdp",
        "interactions": "disabled_pure_cdp",
        "mutations": "disabled_pure_cdp",
        "runtime_enable": False,
    }
    for key, val in expected_pure_cdp.items():
        assert storage.capabilities[key] == val


@pytest.mark.unit
def test_record_cli_and_gui_expose_pure_cdp_mode() -> None:
    args = record_cli._parse_args(["--url", "https://example.com", "--pure-cdp"])
    assert args.pure_cdp is True

    gui_text = (Path(__file__).resolve().parent.parent / "gui.py").read_text(encoding="utf-8")
    assert '"Main Chrome (Pure CDP' in gui_text
    assert '"main_chrome_cdp"' in gui_text


@pytest.mark.integration
def test_pure_cdp_client_end_to_end_mock_server_zero_runtime_enable(tmp_path: Path) -> None:
    """Verify full network/body/redirect/POST/WS/nav/cookie capture without Runtime.enable."""
    received_commands: List[Dict[str, Any]] = []
    ready_event = threading.Event()
    done_event = threading.Event()
    server_state: Dict[str, Any] = {"server": None, "port": None, "error": None}

    html_bytes = b"<html><body>OK</body></html>"
    post_payload = "user=alice&token=secret"
    target_session = "sess-tab-1"

    def _handler(ws) -> None:
        try:
            for raw in ws:
                msg = json.loads(raw)
                received_commands.append(msg)
                mid = msg.get("id")
                method = msg.get("method", "")

                if method == "Target.setAutoAttach":
                    ws.send(json.dumps({"id": mid, "result": {}}))
                    ws.send(
                        json.dumps(
                            {
                                "method": "Target.attachedToTarget",
                                "params": {
                                    "sessionId": target_session,
                                    "waitingForDebugger": False,
                                    "targetInfo": {
                                        "targetId": "tab-1",
                                        "type": "page",
                                        "url": "https://erp.example.test/",
                                    },
                                },
                            }
                        )
                    )
                elif method == "Target.setDiscoverTargets":
                    ws.send(json.dumps({"id": mid, "result": {}}))
                elif method == "Network.enable":
                    ws.send(json.dumps({"id": mid, "sessionId": target_session, "result": {}}))
                elif method == "Page.enable":
                    ws.send(json.dumps({"id": mid, "sessionId": target_session, "result": {}}))
                    # Emit navigation + redirect hop + final 200 HTML + POST + WS lifecycle.
                    ws.send(
                        json.dumps(
                            {
                                "sessionId": target_session,
                                "method": "Page.frameNavigated",
                                "params": {
                                    "frame": {
                                        "id": "frame-1",
                                        "url": "https://erp.example.test/",
                                        "loaderId": "loader-1",
                                    }
                                },
                            }
                        )
                    )
                    # Redirect hop (307 http -> https) reusing req-doc
                    ws.send(
                        json.dumps(
                            {
                                "sessionId": target_session,
                                "method": "Network.requestWillBeSent",
                                "params": {
                                    "requestId": "req-doc",
                                    "loaderId": "loader-1",
                                    "frameId": "frame-1",
                                    "type": "Document",
                                    "request": {
                                        "url": "http://erp.example.test/",
                                        "method": "GET",
                                        "headers": {"Accept": "text/html"},
                                    },
                                    "initiator": {"type": "other"},
                                },
                            }
                        )
                    )
                    ws.send(
                        json.dumps(
                            {
                                "sessionId": target_session,
                                "method": "Network.requestWillBeSent",
                                "params": {
                                    "requestId": "req-doc",
                                    "loaderId": "loader-1",
                                    "frameId": "frame-1",
                                    "type": "Document",
                                    "request": {
                                        "url": "https://erp.example.test/",
                                        "method": "GET",
                                        "headers": {"Accept": "text/html"},
                                    },
                                    "redirectResponse": {
                                        "status": 307,
                                        "statusText": "Temporary Redirect",
                                        "headers": {"Location": "https://erp.example.test/"},
                                        "mimeType": "text/html",
                                    },
                                    "initiator": {"type": "other"},
                                },
                            }
                        )
                    )
                    ws.send(
                        json.dumps(
                            {
                                "sessionId": target_session,
                                "method": "Network.responseReceived",
                                "params": {
                                    "requestId": "req-doc",
                                    "response": {
                                        "status": 200,
                                        "statusText": "OK",
                                        "headers": {"Content-Type": "text/html; charset=utf-8"},
                                        "mimeType": "text/html",
                                    },
                                },
                            }
                        )
                    )
                    ws.send(
                        json.dumps(
                            {
                                "sessionId": target_session,
                                "method": "Network.loadingFinished",
                                "params": {"requestId": "req-doc", "encodedDataLength": len(html_bytes)},
                            }
                        )
                    )
                    # POST request requiring async getRequestPostData
                    ws.send(
                        json.dumps(
                            {
                                "sessionId": target_session,
                                "method": "Network.requestWillBeSent",
                                "params": {
                                    "requestId": "req-post",
                                    "frameId": "frame-1",
                                    "type": "XHR",
                                    "request": {
                                        "url": "https://erp.example.test/api/login",
                                        "method": "POST",
                                        "headers": {"Content-Type": "application/x-www-form-urlencoded"},
                                        "hasPostData": True,
                                    },
                                    "initiator": {"type": "script"},
                                },
                            }
                        )
                    )
                    ws.send(
                        json.dumps(
                            {
                                "sessionId": target_session,
                                "method": "Network.responseReceived",
                                "params": {
                                    "requestId": "req-post",
                                    "response": {
                                        "status": 204,
                                        "statusText": "No Content",
                                        "headers": {},
                                        "mimeType": "",
                                    },
                                },
                            }
                        )
                    )
                    ws.send(
                        json.dumps(
                            {
                                "sessionId": target_session,
                                "method": "Network.loadingFinished",
                                "params": {"requestId": "req-post", "encodedDataLength": 0},
                            }
                        )
                    )
                    # WebSocket lifecycle
                    ws.send(
                        json.dumps(
                            {
                                "sessionId": target_session,
                                "method": "Network.webSocketCreated",
                                "params": {"requestId": "ws-1", "url": "wss://erp.example.test/ws"},
                            }
                        )
                    )
                    ws.send(
                        json.dumps(
                            {
                                "sessionId": target_session,
                                "method": "Network.webSocketFrameSent",
                                "params": {
                                    "requestId": "ws-1",
                                    "response": {"opcode": 1, "payloadData": "ping"},
                                },
                            }
                        )
                    )
                    ws.send(
                        json.dumps(
                            {
                                "sessionId": target_session,
                                "method": "Network.webSocketClosed",
                                "params": {"requestId": "ws-1", "code": 1000, "reason": "done"},
                            }
                        )
                    )
                elif method == "Network.getResponseBody":
                    ws.send(
                        json.dumps(
                            {
                                "id": mid,
                                "sessionId": msg.get("sessionId"),
                                "result": {
                                    "body": base64.b64encode(html_bytes).decode("ascii"),
                                    "base64Encoded": True,
                                },
                            }
                        )
                    )
                elif method == "Network.getRequestPostData":
                    ws.send(
                        json.dumps(
                            {
                                "id": mid,
                                "sessionId": msg.get("sessionId"),
                                "result": {"postData": post_payload},
                            }
                        )
                    )
                elif method == "Storage.getCookies":
                    ws.send(
                        json.dumps(
                            {
                                "id": mid,
                                "result": {
                                    "cookies": [
                                        {"name": "sid", "value": "abc", "domain": ".erp.example.test"},
                                        {"name": "other", "value": "xyz", "domain": "unrelated.invalid"},
                                    ]
                                },
                            }
                        )
                    )
                    done_event.set()
        except ConnectionClosed:
            pass

    def _run_server() -> None:
        try:
            with ws_serve(_handler, "127.0.0.1", 0) as srv:
                server_state["server"] = srv
                server_state["port"] = int(srv.socket.getsockname()[1])
                ready_event.set()
                srv.serve_forever()
        except Exception as exc:
            server_state["error"] = exc
            ready_event.set()

    srv_thread = threading.Thread(target=_run_server, daemon=True)
    srv_thread.start()
    assert ready_event.wait(timeout=5.0)
    assert server_state["error"] is None
    ws_url = f"ws://127.0.0.1:{server_state['port']}/devtools/browser/test"

    cap_base = tmp_path / "captures"
    cfg = AppConfig(output_dir=str(cap_base), enable_cdp=True, save_cookies=True)
    storage = StorageManager(str(cap_base), cfg=cfg)
    storage.set_capabilities(
        {
            "downloads": "unsupported_pure_cdp",
            "shadow_dom": "disabled_pure_cdp",
            "interactions": "disabled_pure_cdp",
            "mutations": "disabled_pure_cdp",
            "runtime_enable": False,
        }
    )
    recorder = NetworkRecorder(storage, None, cfg=cfg)
    recorder.start_recording()

    client_ready = threading.Event()
    client = PureCDPClient(ws_url, recorder, cfg, on_ready=client_ready.set)
    client_thread = threading.Thread(target=client.run, daemon=True)
    client_thread.start()

    try:
        assert client_ready.wait(timeout=5.0)
        # Wait briefly for manifest transactions to process
        deadline = time.time() + 5.0
        while time.time() < deadline:
            with recorder.lock:
                if recorder.seq_counter >= 3 and "erp.example.test" in recorder.recorded_hosts:
                    break
            time.sleep(0.05)
        time.sleep(0.3)
        assert client.snapshot_cookies(timeout=3.0) is True
        assert done_event.wait(timeout=3.0)
    finally:
        recorder.begin_drain()
        client.stop()
        client_thread.join(timeout=5.0)
        recorder.seal_and_flush()
        storage.finalize()
        storage.close_handles()
        server_state["server"].shutdown()
        srv_thread.join(timeout=5.0)

    # Critical assertion: NEVER sent Runtime.*, Log.enable, or Debugger.enable.
    sent_methods = [m.get("method", "") for m in received_commands]
    assert not any(m.startswith("Runtime.") for m in sent_methods), sent_methods
    assert "Log.enable" not in sent_methods
    assert "Debugger.enable" not in sent_methods

    session_dir = Path(storage.capture_dir)
    txns = [
        json.loads(line)
        for line in (session_dir / "manifest.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert any(t["url"] == "http://erp.example.test/" and t["status"] == 307 for t in txns), txns
    doc_txn = next(t for t in txns if t["url"] == "https://erp.example.test/" and t["status"] == 200)
    assert doc_txn["body_status"] == "SAVED"
    assert (session_dir / doc_txn["resource"]["file_path"]).read_bytes() == html_bytes

    post_txn = next(t for t in txns if t["url"] == "https://erp.example.test/api/login")
    assert post_txn["post_data"] == post_payload
    assert post_txn["post_data_sha256"] == hashlib.sha256(post_payload.encode("utf-8")).hexdigest()

    navs = [
        json.loads(line)
        for line in (session_dir / "navigation.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert any(n["to_url"] == "https://erp.example.test/" for n in navs)

    ws_records = [
        json.loads(line)
        for line in (session_dir / "websocket.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert any(r.get("type") == "frame" and r.get("payload") == "ping" for r in ws_records)
    assert any(r.get("type") == "connection" and r.get("status") == "CLOSED" for r in ws_records)

    session_json = json.loads((session_dir / "session.json").read_text(encoding="utf-8"))
    assert session_json["capabilities"]["runtime_enable"] is False
    cookie_names = [c["name"] for c in session_json["context_cookies"]]
    assert cookie_names == ["sid"], f"Expected only scoped sid cookie, got {cookie_names}"
