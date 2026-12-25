"""Unit tests for NET-01 (TLS preservation), NET-02 (response_provenance), and NET-03 (extraInfo)."""

import json
import os
import time

import pytest

from conftest import FakeFrame, FakePage, FakeRequest, FakeResponse
from config import AppConfig
from models import BodyStatus, ResourceRecord, SCHEMA_VERSION, TransactionState
from network_recorder import NetworkRecorder, _snapshot_txn
from storage import StorageManager


def _make_recorder(capture_dir: str, gui_queue, *, cdp_only_grace_sec: float = 0.05):
    cfg = AppConfig()
    storage = StorageManager(capture_dir, cfg=cfg)
    recorder = NetworkRecorder(
        storage,
        gui_queue,
        cfg=cfg,
        drain_timeout=0.05,
        cdp_only_grace_sec=cdp_only_grace_sec,
    )
    recorder.start_recording()
    return recorder, storage, cfg


def _read_manifest(storage: StorageManager, recorder: NetworkRecorder = None):
    if recorder is not None:
        recorder.flush_persistence()
    if not os.path.exists(storage.manifest_path):
        return []
    with open(storage.manifest_path, "r", encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def _sample_cdp_timing():
    return {
        "requestTime": 100.25,
        "proxyStart": 0.1,
        "proxyEnd": 0.2,
        "dnsStart": 0.0,
        "dnsEnd": 1.0,
        "connectStart": 1.0,
        "connectEnd": 2.0,
        "sslStart": 1.2,
        "sslEnd": 1.9,
        "workerStart": -1,
        "workerReady": -1,
        "sendStart": 2.0,
        "sendEnd": 2.5,
        "pushStart": 0,
        "pushEnd": 0,
        "receiveHeadersStart": 4.0,
        "receiveHeadersEnd": 5.0,
    }


def _sample_pw_timing():
    return {
        "domainLookupStart": 0.0,
        "domainLookupEnd": 1.0,
        "connectStart": 1.0,
        "connectEnd": 2.0,
        "requestStart": 2.0,
        "responseStart": 5.0,
    }


def _sample_tls():
    return {
        "protocol": "TLS 1.3",
        "cipher": "TLS_AES_128_GCM_SHA256",
        "keyExchange": "",
        "issuer": "Let's Encrypt Authority",
        "subjectName": "example.com",
        "validFrom": 1700000000,
        "validTo": 1710000000,
    }


def _sample_cdp_response(url="https://example.com/api", *, with_tls=True, remote_ip="93.184.216.34", proto="h2"):
    resp = {
        "url": url,
        "status": 200,
        "statusText": "OK",
        "headers": {"content-type": "application/json"},
        "mimeType": "application/json",
        "remoteIPAddress": remote_ip,
        "remotePort": 443,
        "protocol": proto,
        "fromDiskCache": False,
        "fromServiceWorker": False,
        "fromPrefetchCache": False,
        "connectionReused": True,
        "connectionId": 42,
        "encodedDataLength": 1234,
        "securityState": "secure" if with_tls else "neutral",
        "timing": _sample_cdp_timing(),
    }
    if with_tls:
        resp["securityDetails"] = _sample_tls()
    return resp


@pytest.mark.unit
class TestSchemaAndSnapshotIsolation:
    def test_schema_version_stays_3_and_additive_defaults(self):
        assert SCHEMA_VERSION == 3
        txn = TransactionState(
            id="t1",
            sequence=1,
            url="https://example.com/",
            method="GET",
            request_headers={"accept": "*/*"},
            request_time="2026-12-25T00:00:00",
            resource_type="document",
            page_id="page-001",
            frame_id="f1",
            frame_url="https://example.com/",
        )
        assert txn.schema_version == 3
        assert txn.tls_security_details is None
        assert txn.extra_request_headers == {}
        assert txn.extra_response_headers == {}
        assert txn.extra_response_status_code is None
        assert txn.extra_response_headers_text is None
        assert txn.extra_request_metadata is None
        assert txn.extra_response_metadata is None
        assert txn.response_provenance is None

    def test_snapshot_txn_deep_copies_tls_provenance_and_extrainfo(self):
        orig = TransactionState(
            id="cdp-snap",
            sequence=7,
            url="https://example.com/snap",
            method="GET",
            request_headers={"x-req": "1"},
            request_time="2026-12-25T00:00:00",
            resource_type="xhr",
            page_id="page-001",
            frame_id="FA",
            frame_url="https://example.com/",
            initiator={"type": "script", "stack": {"callFrames": [{"url": "app.js"}]}},
            response_headers={"content-type": "application/json"},
            resource=ResourceRecord("resources/r.json", 10, "abc", "application/json", ".json"),
            body_status=BodyStatus.SAVED.value,
            collision_candidates=[1, 2],
            tls_security_details=_sample_tls(),
            extra_request_headers={"Authorization": "Bearer secret-tok"},
            extra_response_headers={"Set-Cookie": "a=1\nb=2"},
            extra_response_status_code=200,
            extra_response_headers_text="HTTP/1.1 200 OK\r\nSet-Cookie: a=1\r\n\r\n",
            extra_request_metadata={"associated_cookies": [{"cookie": {"name": "sid"}}]},
            extra_response_metadata={"set_cookie_list": ["a=1", "b=2"]},
            response_provenance={"remote_ip": "1.2.3.4", "timing": {"requestTime": 1.5}},
        )

        snap = _snapshot_txn(orig)

        # Mutate every mutable field on original after snapshotting
        orig.tls_security_details["cipher"] = "MUTATED"
        orig.response_provenance["timing"]["requestTime"] = 999.0
        orig.extra_request_headers["Authorization"] = "MUTATED"
        orig.extra_response_headers["Set-Cookie"] = "MUTATED"
        orig.extra_request_metadata["associated_cookies"][0]["cookie"]["name"] = "MUTATED"
        orig.extra_response_metadata["set_cookie_list"].append("MUTATED")
        orig.initiator["stack"]["callFrames"][0]["url"] = "MUTATED"
        orig.collision_candidates.append(99)

        assert snap.tls_security_details["cipher"] == "TLS_AES_128_GCM_SHA256"
        assert snap.response_provenance["remote_ip"] == "1.2.3.4"
        assert snap.response_provenance["timing"]["requestTime"] == 1.5
        assert snap.extra_request_headers["Authorization"] == "Bearer secret-tok"
        assert snap.extra_response_headers["Set-Cookie"] == "a=1\nb=2"
        assert snap.extra_response_status_code == 200
        assert snap.extra_response_headers_text.startswith("HTTP/1.1 200 OK")
        assert snap.extra_request_metadata["associated_cookies"][0]["cookie"]["name"] == "sid"
        assert snap.extra_response_metadata["set_cookie_list"] == ["a=1", "b=2"]
        # Adjacency fields remain faithfully copied
        assert snap.initiator["stack"]["callFrames"][0]["url"] == "app.js"
        assert snap.collision_candidates == [1, 2]
        assert snap.request_headers == {"x-req": "1"}
        assert snap.response_headers == {"content-type": "application/json"}
        assert snap.resource.sha256 == "abc"
        assert snap.body_status == BodyStatus.SAVED.value


@pytest.mark.unit
class TestTlsAndProvenanceManifestPaths:
    def test_cdp_correlated_handle_response_path_preserves_tls_and_provenance(self, isolated_capture_dir, gui_queue):
        recorder, storage, _ = _make_recorder(isolated_capture_dir, gui_queue)
        page = FakePage("page-001")
        frame = FakeFrame("f1", page)

        recorder.attach_cdp_request("https://example.com/api", "GET", "cdp-1", {"type": "fetch"}, {"frameId": "FA"}, "page-001")
        recorder.attach_cdp_response({"requestId": "cdp-1", "response": _sample_cdp_response()})

        req = FakeRequest("pw-1", "https://example.com/api", frame=frame, timing=_sample_pw_timing())
        resp = FakeResponse(req, body=b'{"ok":true}')
        recorder.handle_request(req, "page-001")
        recorder.handle_response(resp)
        recorder.handle_request_finished(req)

        rows = _read_manifest(storage, recorder)
        assert len(rows) == 1
        row = rows[0]
        assert row["correlation_state"] == "CDP_CORRELATED"
        assert row["schema_version"] == 3
        assert row["tls_security_details"]["protocol"] == "TLS 1.3"
        assert row["tls_security_details"]["cipher"] == "TLS_AES_128_GCM_SHA256"
        prov = row["response_provenance"]
        assert prov["remote_ip"] == "93.184.216.34"
        assert prov["remote_port"] == 443
        assert prov["protocol"] == "h2"
        assert prov["from_disk_cache"] is False
        assert prov["from_service_worker"] is False
        assert prov["from_prefetch_cache"] is False
        assert prov["connection_reused"] is True
        assert prov["connection_id"] == 42
        assert prov["encoded_data_length"] == 1234
        assert prov["security_state"] == "secure"
        assert prov["timing"]["requestTime"] == 100.25
        assert prov["timing"]["sslEnd"] == 1.9
        assert prov["timing"]["receiveHeadersEnd"] == 5.0

    def test_handle_request_finished_path2_preserves_tls_and_provenance(self, isolated_capture_dir, gui_queue):
        recorder, storage, _ = _make_recorder(isolated_capture_dir, gui_queue)
        page = FakePage("page-001")
        frame = FakeFrame("f1", page)

        recorder.attach_cdp_request("https://example.com/p2", "GET", "cdp-p2", {"type": "xhr"}, {"frameId": "FA"}, "page-001")
        req = FakeRequest("pw-p2", "https://example.com/p2", frame=frame, timing=_sample_pw_timing())
        recorder.handle_request(req, "page-001")
        # CDP response arrives AFTER handle_request, and handle_response didn't run first
        recorder.attach_cdp_response({"requestId": "cdp-p2", "response": _sample_cdp_response("https://example.com/p2")})
        recorder.handle_request_finished(req)

        rows = _read_manifest(storage, recorder)
        assert len(rows) == 1
        assert rows[0]["correlation_state"] == "CDP_CORRELATED"
        assert rows[0]["tls_security_details"]["subjectName"] == "example.com"
        assert rows[0]["response_provenance"]["protocol"] == "h2"

    def test_handle_request_failed_path2_preserves_tls_and_provenance(self, isolated_capture_dir, gui_queue):
        recorder, storage, _ = _make_recorder(isolated_capture_dir, gui_queue)
        page = FakePage("page-001")
        frame = FakeFrame("f1", page)

        recorder.attach_cdp_request("https://example.com/fail", "GET", "cdp-f2", {"type": "xhr"}, {"frameId": "FA"}, "page-001")
        req = FakeRequest("pw-f2", "https://example.com/fail", frame=frame, timing=_sample_pw_timing())
        req.failure = "net::ERR_ABORTED"
        recorder.handle_request(req, "page-001")
        recorder.attach_cdp_response({"requestId": "cdp-f2", "response": _sample_cdp_response("https://example.com/fail")})
        recorder.handle_request_failed(req)

        rows = _read_manifest(storage, recorder)
        assert len(rows) == 1
        assert rows[0]["correlation_state"] == "FAILED_CORRELATED"
        assert rows[0]["id"] == "cdp-f2"
        assert rows[0]["tls_security_details"]["protocol"] == "TLS 1.3"
        assert rows[0]["response_provenance"]["remote_ip"] == "93.184.216.34"

    def test_cdp_only_uncorrelated_and_failed_preserve_tls_and_provenance(self, isolated_capture_dir, gui_queue):
        recorder, storage, _ = _make_recorder(isolated_capture_dir, gui_queue, cdp_only_grace_sec=0.0)

        recorder.attach_cdp_request("https://example.com/only", "GET", "cdp-only", {"type": "fetch"}, {"frameId": "FA"}, "page-001")
        recorder.attach_cdp_response({"requestId": "cdp-only", "response": _sample_cdp_response("https://example.com/only")})
        recorder.attach_cdp_loading_finished("cdp-only", encoded_data_length=555)
        recorder.reconcile_cdp_only(now=time.monotonic() + 10.0)

        recorder.attach_cdp_request("https://example.com/cdp-fail", "GET", "cdp-fail", {"type": "fetch"}, {"frameId": "FA"}, "page-001")
        recorder.attach_cdp_response({"requestId": "cdp-fail", "response": _sample_cdp_response("https://example.com/cdp-fail")})
        recorder.attach_cdp_loading_finished("cdp-fail", error="net::ERR_FAILED")

        rows = {r["id"]: r for r in _read_manifest(storage, recorder)}
        assert rows["cdp-only"]["correlation_state"] == "CDP_ONLY_UNCORRELATED"
        assert rows["cdp-only"]["tls_security_details"]["protocol"] == "TLS 1.3"
        assert rows["cdp-only"]["response_provenance"]["protocol"] == "h2"
        assert rows["cdp-fail"]["correlation_state"] == "CDP_ONLY_FAILED"
        assert rows["cdp-fail"]["tls_security_details"]["protocol"] == "TLS 1.3"
        assert rows["cdp-fail"]["response_provenance"]["remote_ip"] == "93.184.216.34"

    def test_seal_and_flush_orphan_preserves_tls_and_provenance(self, isolated_capture_dir, gui_queue):
        recorder, storage, _ = _make_recorder(isolated_capture_dir, gui_queue)

        recorder.attach_cdp_request("https://example.com/orphan", "GET", "cdp-orph", {"type": "fetch"}, {"frameId": "FA"}, "page-001")
        recorder.attach_cdp_response({"requestId": "cdp-orph", "response": _sample_cdp_response("https://example.com/orphan")})
        recorder.seal_and_flush()

        rows = _read_manifest(storage, recorder)
        assert len(rows) == 1
        assert rows[0]["id"] == "cdp-orph"
        assert rows[0]["tls_security_details"]["protocol"] == "TLS 1.3"
        assert rows[0]["response_provenance"]["connection_id"] == 42

    def test_http_without_tls_emits_null_tls_security_details(self, isolated_capture_dir, gui_queue):
        recorder, storage, _ = _make_recorder(isolated_capture_dir, gui_queue)
        page = FakePage("page-001")
        frame = FakeFrame("f1", page)

        recorder.attach_cdp_request("http://example.com/plain", "GET", "cdp-http", {"type": "fetch"}, {"frameId": "FA"}, "page-001")
        recorder.attach_cdp_response({
            "requestId": "cdp-http",
            "response": _sample_cdp_response("http://example.com/plain", with_tls=False, proto="http/1.1"),
        })
        req = FakeRequest("pw-http", "http://example.com/plain", frame=frame, timing=_sample_pw_timing())
        resp = FakeResponse(req, body=b"hi")
        recorder.handle_request(req, "page-001")
        recorder.handle_response(resp)
        recorder.handle_request_finished(req)

        rows = _read_manifest(storage, recorder)
        assert len(rows) == 1
        assert rows[0]["tls_security_details"] is None
        assert rows[0]["response_provenance"]["protocol"] == "http/1.1"
        assert rows[0]["response_provenance"]["security_state"] == "neutral"

    def test_repeated_attach_cdp_response_updates_provenance_idempotently(self, isolated_capture_dir, gui_queue):
        recorder, storage, _ = _make_recorder(isolated_capture_dir, gui_queue)

        recorder.attach_cdp_request("https://example.com/idem", "GET", "cdp-idem", {"type": "fetch"}, {"frameId": "FA"}, "page-001")
        recorder.attach_cdp_response({
            "requestId": "cdp-idem",
            "response": _sample_cdp_response("https://example.com/idem", remote_ip="1.1.1.1", proto="http/1.1"),
        })
        recorder.attach_cdp_response({
            "requestId": "cdp-idem",
            "response": _sample_cdp_response("https://example.com/idem", remote_ip="2.2.2.2", proto="h2"),
        })

        # Same fp must not duplicate request_id in cdp_timing_fps bucket
        rec = recorder.pending_cdp["cdp-idem"]
        assert recorder.cdp_timing_fps[rec.fp] == ["cdp-idem"]
        assert rec.response_provenance["remote_ip"] == "2.2.2.2"
        assert rec.response_provenance["protocol"] == "h2"
