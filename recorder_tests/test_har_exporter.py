"""Tests for Phase 11-02 (VIS-02): HAR 1.2 exporter & standalone CLI."""

from __future__ import annotations

import base64
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

import har_exporter


_REPO_ROOT = Path(__file__).resolve().parent.parent


def _write_sample_capture(cap_dir: Path, schema_version: int = 3) -> Path:
    cap_dir.mkdir(parents=True, exist_ok=True)
    res_dir = cap_dir / "resources"
    res_dir.mkdir(exist_ok=True)

    text_body = b"<!DOCTYPE html><html><body>hi</body></html>"
    bin_body = bytes(range(16))
    (res_dir / "index.html").write_bytes(text_body)
    (res_dir / "blob.bin").write_bytes(bin_body)

    (cap_dir / "session.json").write_text(
        json.dumps({"schema_version": schema_version, "session_id": f"s-{schema_version}"}),
        encoding="utf-8",
    )
    (cap_dir / "navigation.jsonl").write_text(
        json.dumps({
            "navigation_id": "nav-1",
            "page_id": "page-001",
            "frame_id": "f1",
            "timestamp": "2026-12-24T12:00:00.000",
            "from_url": None,
            "to_url": "https://example.test/start",
            "type": "document_navigation",
            "reason": "initial",
            "status": 200,
            "success": True,
            "document_request_sequence": 1,
            "dom_snapshot_id": None,
        }) + "\n",
        encoding="utf-8",
    )
    txns = [
        {
            "id": "tx-1",
            "sequence": 1,
            "url": "https://example.test/start?a=1",
            "method": "GET",
            "request_headers": {"accept": "text/html"},
            "request_time": "2026-12-24T12:00:00.100",
            "resource_type": "document",
            "page_id": "page-001",
            "frame_id": "f1",
            "frame_url": "https://example.test/start",
            "status": 200,
            "status_text": "OK",
            "response_headers": {"content-type": "text/html; charset=utf-8"},
            "content_type": "text/html; charset=utf-8",
            "completed": True,
            "finalized": True,
            "body_status": "SAVED",
            "request_cookies": [{"name": "sid", "value": "abc", "domain": "example.test", "path": "/"}],
            "tls_security_details": {"protocol": "TLS 1.3", "cipher": "AES_256_GCM"},
            "resource": {
                "file_path": "resources/index.html",
                "size": len(text_body),
                "sha256": hashlib.sha256(text_body).hexdigest(),
                "mime_type": "text/html; charset=utf-8",
                "extension": ".html",
            },
        },
        {
            "id": "tx-2",
            "sequence": 2,
            "url": "https://example.test/blob.bin",
            "method": "POST",
            "request_headers": {"content-type": "application/json"},
            "post_data": '{"k":1}',
            "request_time": "2026-12-24T12:00:00.200",
            "resource_type": "fetch",
            "page_id": "page-001",
            "frame_id": "f1",
            "frame_url": "https://example.test/start",
            "status": 200,
            "status_text": "OK",
            "response_headers": {"content-type": "application/octet-stream"},
            "content_type": "application/octet-stream",
            "completed": True,
            "finalized": True,
            "body_status": "SAVED",
            "resource": {
                "file_path": "resources/blob.bin",
                "size": len(bin_body),
                "sha256": hashlib.sha256(bin_body).hexdigest(),
                "mime_type": "application/octet-stream",
                "extension": ".bin",
            },
        },
    ]
    (cap_dir / "manifest.jsonl").write_text(
        "\n".join(json.dumps(t) for t in txns) + "\n",
        encoding="utf-8",
    )
    (cap_dir / "websocket.jsonl").write_text(
        json.dumps({"sequence": 1, "direction": "SENT", "payload": "hello-ws"}) + "\n",
        encoding="utf-8",
    )
    return cap_dir


def _snapshot_tree(root: Path) -> dict:
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


@pytest.mark.unit
@pytest.mark.parametrize("schema_version", [1, 2, 3])
def test_har_exporter_v1_v2_v3_and_zero_mutation(tmp_path: Path, schema_version: int):
    cap = _write_sample_capture(tmp_path / f"cap_v{schema_version}", schema_version=schema_version)
    before = _snapshot_tree(cap)
    out_har = tmp_path / f"out_v{schema_version}.har"

    summary = har_exporter.export_capture_to_har(str(cap), str(out_har))
    assert summary["entries"] == 2
    assert summary["pages"] == 1
    assert summary["websocket_events"] == 1
    assert _snapshot_tree(cap) == before, "Source capture must never be mutated"

    har = json.loads(out_har.read_text(encoding="utf-8"))
    log = har["log"]
    assert log["version"] == "1.2"
    assert log["creator"]["name"] == "Browser Recorder"
    assert len(log["pages"]) == 1
    assert len(log["entries"]) == 2
    assert log["_webSocketMessages"][0]["payload"] == "hello-ws"

    e0, e1 = log["entries"]
    assert e0["request"]["queryString"] == [{"name": "a", "value": "1"}]
    assert e0["request"]["cookies"][0]["name"] == "sid"
    assert e0["response"]["content"]["text"] == "<!DOCTYPE html><html><body>hi</body></html>"
    assert "encoding" not in e0["response"]["content"]
    assert e0["_tlsSecurityDetails"]["protocol"] == "TLS 1.3"

    assert e1["request"]["postData"]["text"] == '{"k":1}'
    assert e1["response"]["content"]["encoding"] == "base64"
    assert base64.b64decode(e1["response"]["content"]["text"]) == bytes(range(16))


@pytest.mark.unit
def test_har_exporter_no_bodies_and_max_body_bytes(tmp_path: Path):
    cap = _write_sample_capture(tmp_path / "cap")
    no_body_har = tmp_path / "nobodies.har"
    har_exporter.export_capture_to_har(str(cap), str(no_body_har), include_bodies=False)
    d1 = json.loads(no_body_har.read_text(encoding="utf-8"))
    for entry in d1["log"]["entries"]:
        assert "text" not in entry["response"]["content"]

    capped_har = tmp_path / "capped.har"
    har_exporter.export_capture_to_har(str(cap), str(capped_har), include_bodies=True, max_body_bytes=20)
    d2 = json.loads(capped_har.read_text(encoding="utf-8"))
    assert "text" not in d2["log"]["entries"][0]["response"]["content"]  # 43 bytes > 20
    assert "text" in d2["log"]["entries"][1]["response"]["content"]      # 16 bytes <= 20


@pytest.mark.unit
def test_export_har_cli_exit_codes(tmp_path: Path):
    cap = _write_sample_capture(tmp_path / "cap")
    out_har = tmp_path / "cli.har"
    cli = str(_REPO_ROOT / "export_har_cli.py")

    r_ok = subprocess.run([sys.executable, cli, str(cap), "-o", str(out_har)], capture_output=True, text=True)
    assert r_ok.returncode == 0
    assert out_har.is_file()

    r_missing = subprocess.run([sys.executable, cli, str(tmp_path / "missing"), "-o", str(out_har)], capture_output=True, text=True)
    assert r_missing.returncode == 2

    # Unwritable path (output is an existing directory)
    bad_out = tmp_path / "adir"
    bad_out.mkdir()
    r_err = subprocess.run([sys.executable, cli, str(cap), "-o", str(bad_out)], capture_output=True, text=True)
    assert r_err.returncode == 1


@pytest.mark.unit
def test_har_exporter_maps_response_provenance_backward_compatibly(tmp_path: Path):
    cap = _write_sample_capture(tmp_path / "cap_prov", schema_version=3)
    manifest_path = cap / "manifest.jsonl"
    txns = [json.loads(line) for line in manifest_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    txns[0]["response_provenance"] = {
        "remote_ip": "203.0.113.10",
        "connection_id": 42,
        "from_disk_cache": True,
        "from_prefetch_cache": True,
        "protocol": "h2",
        "from_service_worker": True,
    }
    txns[1].pop("response_provenance", None)
    manifest_path.write_text("\n".join(json.dumps(t) for t in txns) + "\n", encoding="utf-8")

    before = _snapshot_tree(cap)
    out_har = tmp_path / "prov.har"
    summary = har_exporter.export_capture_to_har(str(cap), str(out_har))
    assert summary["entries"] == 2
    assert _snapshot_tree(cap) == before, "Source capture must never be mutated"

    har = json.loads(out_har.read_text(encoding="utf-8"))
    e0, e1 = har["log"]["entries"]

    assert e0["serverIPAddress"] == "203.0.113.10"
    assert e0["connection"] == "42"
    assert isinstance(e0["connection"], str)
    assert e0["cache"] == {"_fromDiskCache": True, "_fromPrefetchCache": True}
    assert e0["_protocol"] == "h2"
    assert e0["_fromServiceWorker"] is True
    assert e0["_sequence"] == 1
    assert e0["_tlsSecurityDetails"]["protocol"] == "TLS 1.3"
    assert e0["request"]["httpVersion"] == "HTTP/1.1"
    assert e0["response"]["httpVersion"] == "HTTP/1.1"
    assert har["log"]["creator"]["version"] == "2.0"

    assert "serverIPAddress" not in e1
    assert "connection" not in e1
    assert "_protocol" not in e1
    assert "_fromServiceWorker" not in e1
    assert e1["cache"] == {}
    assert e1["_sequence"] == 2


@pytest.mark.unit
def test_har_exporter_provenance_edge_cases_and_unredacted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    cap = _write_sample_capture(tmp_path / "cap_edge", schema_version=3)
    manifest_path = cap / "manifest.jsonl"
    txns = [json.loads(line) for line in manifest_path.read_text(encoding="utf-8").splitlines() if line.strip()]

    txns[0]["request_headers"] = {
        "accept": "text/html",
        "authorization": "Bearer secret-tok",
    }
    txns[0]["request_cookies"] = [
        {"name": "sid", "value": "raw-session-secret", "domain": "example.test", "path": "/"}
    ]
    txns[0]["response_headers"] = {
        "content-type": "text/html; charset=utf-8",
        "set-cookie": "sid=raw-val; HttpOnly",
    }
    txns[0]["response_provenance"] = {
        "remote_ip": "",
        "connection_id": True,
        "protocol": "",
        "from_disk_cache": False,
        "from_prefetch_cache": False,
        "from_service_worker": False,
    }
    txns[1]["response_provenance"] = {"connection_id": ""}

    base = {k: v for k, v in txns[1].items() if k not in ("resource", "response_provenance")}
    txns.append({**base, "id": "tx-3", "sequence": 3, "response_provenance": "bad"})
    txns.append({**base, "id": "tx-4", "sequence": 4, "response_provenance": {"connection_id": False}})
    txns.append({
        **base,
        "id": "tx-5",
        "sequence": 5,
        "response_provenance": {
            "remote_ip": "198.51.100.7",
            "connection_id": 77,
            "protocol": "h3",
            "from_disk_cache": True,
            "from_prefetch_cache": False,
            "from_service_worker": False,
        },
    })
    txns.append({**base, "id": "tx-6", "sequence": 6, "response_provenance": {"connection_id": 0}})
    manifest_path.write_text("\n".join(json.dumps(t) for t in txns) + "\n", encoding="utf-8")

    before = _snapshot_tree(cap)
    out_har = tmp_path / "edge.har"
    har_exporter.export_capture_to_har(str(cap), str(out_har))
    assert _snapshot_tree(cap) == before, "Source capture must never be mutated"

    har = json.loads(out_har.read_text(encoding="utf-8"))
    e0, e1, e2, e3, e4, e5 = har["log"]["entries"]

    assert "serverIPAddress" not in e0
    assert "connection" not in e0
    assert "_protocol" not in e0
    assert e0["cache"] == {}
    assert e0["_fromServiceWorker"] is False

    req_headers = {h["name"]: h["value"] for h in e0["request"]["headers"]}
    resp_headers = {h["name"]: h["value"] for h in e0["response"]["headers"]}
    assert req_headers["authorization"] == "Bearer secret-tok"
    assert e0["request"]["cookies"][0]["value"] == "raw-session-secret"
    assert resp_headers["set-cookie"] == "sid=raw-val; HttpOnly"

    assert "connection" not in e1
    assert "serverIPAddress" not in e1
    assert e1["cache"] == {}

    assert "serverIPAddress" not in e2
    assert "connection" not in e2
    assert "_protocol" not in e2
    assert "_fromServiceWorker" not in e2
    assert e2["cache"] == {}

    assert "connection" not in e3
    assert e3["cache"] == {}

    assert e4["serverIPAddress"] == "198.51.100.7"
    assert e4["connection"] == "77"
    assert e4["_protocol"] == "h3"
    assert e4["cache"] == {"_fromDiskCache": True}
    assert e4["_fromServiceWorker"] is False

    assert e5["connection"] == "0"

    # CLI round-trip on the provenance-bearing capture
    cli = str(_REPO_ROOT / "export_har_cli.py")
    cli_har = tmp_path / "cli_prov.har"
    r_cli = subprocess.run([sys.executable, cli, str(cap), "-o", str(cli_har)], capture_output=True, text=True)
    assert r_cli.returncode == 0, r_cli.stderr
    cli_data = json.loads(cli_har.read_text(encoding="utf-8"))
    cli_e4 = cli_data["log"]["entries"][4]
    assert cli_e4["serverIPAddress"] == "198.51.100.7"
    assert cli_e4["connection"] == "77"

    # Simulated os.replace failure cleans up .tmp without mutating source or existing output
    sentinel_bytes = b'{"existing": true}'
    existing_out = tmp_path / "existing.har"
    existing_out.write_bytes(sentinel_bytes)

    def _boom(_src: str, _dst: str) -> None:
        raise OSError("simulated replace failure")

    monkeypatch.setattr(har_exporter.os, "replace", _boom)
    with pytest.raises(OSError, match="simulated replace failure"):
        har_exporter.export_capture_to_har(str(cap), str(existing_out))

    assert existing_out.read_bytes() == sentinel_bytes
    assert not (tmp_path / "existing.har.tmp").exists()
    assert list(tmp_path.glob("*.tmp")) == []
    assert _snapshot_tree(cap) == before, "Failed export must never mutate source capture"
