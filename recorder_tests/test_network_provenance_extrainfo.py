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


@pytest.mark.unit
class TestExtraInfoCorrelationAndSecurity:
    def test_out_of_order_extrainfo_before_between_and_after_correlation(self, isolated_capture_dir, gui_queue):
        recorder, storage, _ = _make_recorder(isolated_capture_dir, gui_queue)
        page = FakePage("page-001")
        frame = FakeFrame("f1", page)

        # Case (a): extraInfo arrives BEFORE attach_cdp_request
        recorder.attach_cdp_request_extra_info({
            "requestId": "cdp-a",
            "headers": {"Cookie": "a=1", "Authorization": "Bearer tok-a"},
        })
        recorder.attach_cdp_response_extra_info({
            "requestId": "cdp-a",
            "statusCode": 200,
            "headers": {"Set-Cookie": "sa=1; HttpOnly"},
            "headersText": "HTTP/1.1 200 OK\r\nSet-Cookie: sa=1; HttpOnly\r\n\r\n",
        })
        recorder.attach_cdp_request("https://example.com/a", "GET", "cdp-a", {"type": "fetch"}, {"frameId": "FA"}, "page-001")
        recorder.attach_cdp_response({"requestId": "cdp-a", "response": _sample_cdp_response("https://example.com/a")})
        req_a = FakeRequest("pw-a", "https://example.com/a", frame=frame, timing=_sample_pw_timing(), headers={"x-base": "a"})
        recorder.handle_request(req_a, "page-001")
        recorder.handle_response(FakeResponse(req_a, body=b"a", headers={"content-type": "text/plain"}))
        recorder.handle_request_finished(req_a)

        # Case (b): extraInfo arrives BETWEEN attach_cdp_request and handle_response
        recorder.attach_cdp_request("https://example.com/b", "GET", "cdp-b", {"type": "fetch"}, {"frameId": "FA"}, "page-001")
        recorder.attach_cdp_request_extra_info({
            "requestId": "cdp-b",
            "headers": {"Cookie": "b=2", "Authorization": "Bearer tok-b"},
        })
        recorder.attach_cdp_response({"requestId": "cdp-b", "response": _sample_cdp_response("https://example.com/b")})
        recorder.attach_cdp_response_extra_info({
            "requestId": "cdp-b",
            "statusCode": 200,
            "headers": {"Set-Cookie": "sb=2; Secure"},
        })
        req_b = FakeRequest("pw-b", "https://example.com/b", frame=frame, timing=_sample_pw_timing(), headers={"x-base": "b"})
        recorder.handle_request(req_b, "page-001")
        recorder.handle_response(FakeResponse(req_b, body=b"b", headers={"content-type": "text/plain"}))
        recorder.handle_request_finished(req_b)

        # Case (c): extraInfo arrives AFTER handle_response moves txn to active_transactions
        recorder.attach_cdp_request("https://example.com/c", "GET", "cdp-c", {"type": "fetch"}, {"frameId": "FA"}, "page-001")
        recorder.attach_cdp_response({"requestId": "cdp-c", "response": _sample_cdp_response("https://example.com/c")})
        req_c = FakeRequest("pw-c", "https://example.com/c", frame=frame, timing=_sample_pw_timing(), headers={"x-base": "c"})
        recorder.handle_request(req_c, "page-001")
        recorder.handle_response(FakeResponse(req_c, body=b"c", headers={"content-type": "text/plain"}))
        assert "cdp-c" in recorder.active_transactions
        recorder.attach_cdp_request_extra_info({
            "requestId": "cdp-c",
            "headers": {"Cookie": "c=3", "Authorization": "Bearer tok-c"},
        })
        recorder.attach_cdp_response_extra_info({
            "requestId": "cdp-c",
            "statusCode": 200,
            "headers": {"Set-Cookie": "sc=3; SameSite=Lax"},
            "headersText": "HTTP/2 200\r\nset-cookie: sc=3; SameSite=Lax\r\n\r\n",
        })
        recorder.handle_request_finished(req_c)

        rows = {r["id"]: r for r in _read_manifest(storage, recorder)}
        for cid, tok, sc in (
            ("cdp-a", "Bearer tok-a", "sa=1; HttpOnly"),
            ("cdp-b", "Bearer tok-b", "sb=2; Secure"),
            ("cdp-c", "Bearer tok-c", "sc=3; SameSite=Lax"),
        ):
            row = rows[cid]
            assert row["extra_request_headers"]["Authorization"] == tok
            assert row["extra_response_headers"]["Set-Cookie"] == sc
            assert row["extra_response_metadata"]["set_cookie_list"] == [sc]
            assert row["extra_response_status_code"] == 200
            # Base headers stay distinct from extra_* wire headers
            assert "Authorization" not in row["request_headers"]
            assert "Set-Cookie" not in row["response_headers"]
        # Hop cursors cleaned up after completion
        for cid in ("cdp-a", "cdp-b", "cdp-c"):
            assert cid not in recorder._active_hop_index
            assert cid not in recorder._cdp_cur_hop
            assert cid not in recorder._cdp_extra_req_cursor
            assert cid not in recorder._cdp_extra_resp_cursor

    def test_redirect_chain_isolates_hops_cleans_fp_and_archives_redirect_hops(self, isolated_capture_dir, gui_queue):
        recorder, storage, _ = _make_recorder(isolated_capture_dir, gui_queue)
        page = FakePage("page-001")
        frame = FakeFrame("f1", page)

        hop0_timing = _sample_cdp_timing()
        hop0_timing["receiveHeadersEnd"] = 3.0
        hop1_timing = _sample_cdp_timing()
        hop1_timing["receiveHeadersEnd"] = 9.0
        pw_hop1_timing = _sample_pw_timing()
        pw_hop1_timing["responseStart"] = 9.0

        # Hop 0 request + response + extraInfo
        recorder.attach_cdp_request("https://example.com/start", "GET", "cdp-redir", {"type": "document"}, {"frameId": "FA"}, "page-001")
        recorder.attach_cdp_request_extra_info({"requestId": "cdp-redir", "headers": {"Cookie": "pre=0"}})
        recorder.attach_cdp_response({
            "requestId": "cdp-redir",
            "response": {
                "url": "https://example.com/start",
                "status": 302,
                "headers": {"Location": "https://example.com/final"},
                "timing": hop0_timing,
            },
        })
        old_fp = recorder.pending_cdp["cdp-redir"].fp
        assert old_fp is not None
        assert "cdp-redir" in recorder.cdp_timing_fps[old_fp]

        recorder.attach_cdp_response_extra_info({
            "requestId": "cdp-redir",
            "statusCode": 302,
            "headers": {"Set-Cookie": "hop0=1; Path=/", "Location": "https://example.com/final"},
        })

        # Redirect transition to hop 1 with redirectHasExtraInfo=True
        recorder.attach_cdp_request(
            "https://example.com/final",
            "GET",
            "cdp-redir",
            {"type": "document"},
            {
                "frameId": "FA",
                "redirectHasExtraInfo": True,
                "redirectResponse": {
                    "url": "https://example.com/start",
                    "status": 302,
                    "headers": {"Location": "https://example.com/final"},
                },
            },
            "page-001",
        )
        # Old hop 0 timing fp MUST be removed from cdp_timing_fps
        assert old_fp not in recorder.cdp_timing_fps
        assert recorder.pending_cdp["cdp-redir"].hop_index == 1
        assert recorder.pending_cdp["cdp-redir"].extra_response_headers == {}

        # Hop 1 extraInfo + response + PW correlation
        recorder.attach_cdp_request_extra_info({"requestId": "cdp-redir", "headers": {"Cookie": "hop0=1"}})
        hop1_resp = _sample_cdp_response("https://example.com/final")
        hop1_resp["timing"] = hop1_timing
        recorder.attach_cdp_response({"requestId": "cdp-redir", "response": hop1_resp})
        recorder.attach_cdp_response_extra_info({
            "requestId": "cdp-redir",
            "statusCode": 200,
            "headers": {"Set-Cookie": "hop1=2; Path=/"},
        })

        req = FakeRequest("pw-r1", "https://example.com/final", frame=frame, timing=pw_hop1_timing)
        recorder.handle_request(req, "page-001")
        recorder.handle_response(FakeResponse(req, body=b"final"))
        recorder.handle_request_finished(req)

        rows = _read_manifest(storage, recorder)
        assert len(rows) == 1
        row = rows[0]
        assert row["extra_response_headers"]["Set-Cookie"] == "hop1=2; Path=/"
        assert row["extra_response_metadata"]["set_cookie_list"] == ["hop1=2; Path=/"]
        assert row["extra_request_headers"]["Cookie"] == "hop0=1"
        hops = row["response_provenance"]["redirect_hops"]
        assert len(hops) == 1
        assert hops[0]["hop_index"] == 0
        assert hops[0]["url"] == "https://example.com/start"
        assert hops[0]["status"] == 302
        assert hops[0]["location"] == "https://example.com/final"
        assert hops[0]["extra_response_headers"]["Set-Cookie"] == "hop0=1; Path=/"
        assert hops[0]["set_cookie_list"] == ["hop0=1; Path=/"]

    def test_redirect_has_extra_info_false_skips_hop_cursor(self, isolated_capture_dir, gui_queue):
        recorder, storage, _ = _make_recorder(isolated_capture_dir, gui_queue)
        page = FakePage("page-001")
        frame = FakeFrame("f1", page)

        recorder.attach_cdp_request("https://example.com/hsts", "GET", "cdp-hsts", {}, {"frameId": "FA"}, "page-001")
        recorder.attach_cdp_request(
            "https://example.com/hsts-final",
            "GET",
            "cdp-hsts",
            {},
            {
                "frameId": "FA",
                "redirectHasExtraInfo": False,
                "redirectResponse": {"url": "https://example.com/hsts", "status": 307, "headers": {"Location": "https://example.com/hsts-final"}},
            },
            "page-001",
        )
        assert recorder._cdp_extra_resp_cursor["cdp-hsts"] == 1
        assert recorder._cdp_extra_req_cursor["cdp-hsts"] == 1

        recorder.attach_cdp_request_extra_info({"requestId": "cdp-hsts", "headers": {"Authorization": "Bearer hop1-only"}})
        recorder.attach_cdp_response({"requestId": "cdp-hsts", "response": _sample_cdp_response("https://example.com/hsts-final")})
        recorder.attach_cdp_response_extra_info({"requestId": "cdp-hsts", "statusCode": 200, "headers": {"Set-Cookie": "h1=yes"}})

        req = FakeRequest("pw-hsts", "https://example.com/hsts-final", frame=frame, timing=_sample_pw_timing())
        recorder.handle_request(req, "page-001")
        recorder.handle_response(FakeResponse(req, body=b"ok"))
        recorder.handle_request_finished(req)

        rows = _read_manifest(storage, recorder)
        assert len(rows) == 1
        assert rows[0]["extra_request_headers"]["Authorization"] == "Bearer hop1-only"
        assert rows[0]["extra_response_headers"]["Set-Cookie"] == "h1=yes"

    def test_late_hop0_extrainfo_does_not_overwrite_active_hop1(self, isolated_capture_dir, gui_queue):
        recorder, storage, _ = _make_recorder(isolated_capture_dir, gui_queue)
        page = FakePage("page-001")
        frame = FakeFrame("f1", page)

        recorder.attach_cdp_request("https://example.com/r0", "GET", "cdp-late", {}, {"frameId": "FA"}, "page-001")
        recorder.attach_cdp_request(
            "https://example.com/r1",
            "GET",
            "cdp-late",
            {},
            {
                "frameId": "FA",
                "redirectHasExtraInfo": True,
                "redirectResponse": {"url": "https://example.com/r0", "status": 302, "headers": {"Location": "https://example.com/r1"}},
            },
            "page-001",
        )
        recorder.attach_cdp_response({"requestId": "cdp-late", "response": _sample_cdp_response("https://example.com/r1")})
        req = FakeRequest("pw-late", "https://example.com/r1", frame=frame, timing=_sample_pw_timing())
        recorder.handle_request(req, "page-001")
        recorder.handle_response(FakeResponse(req, body=b"hop1"))
        assert recorder._active_hop_index["cdp-late"] == 1

        # First responseReceivedExtraInfo corresponds to hop 0 (cursor 0 -> 1); MUST NOT overwrite active hop 1
        recorder.attach_cdp_response_extra_info({
            "requestId": "cdp-late",
            "statusCode": 302,
            "headers": {"Set-Cookie": "stale_hop0=WRONG"},
        })
        assert recorder.active_transactions["cdp-late"].extra_response_headers == {}

        # Second responseReceivedExtraInfo corresponds to hop 1 (cursor 1 -> 2); MUST attach to hop 1
        recorder.attach_cdp_response_extra_info({
            "requestId": "cdp-late",
            "statusCode": 200,
            "headers": {"Set-Cookie": "real_hop1=RIGHT"},
        })
        recorder.handle_request_finished(req)

        rows = _read_manifest(storage, recorder)
        assert len(rows) == 1
        assert rows[0]["extra_response_headers"]["Set-Cookie"] == "real_hop1=RIGHT"
        assert rows[0]["extra_response_status_code"] == 200

    def test_unredacted_headers_and_cookie_metadata_preserved_verbatim(self, isolated_capture_dir, gui_queue):
        recorder, storage, _ = _make_recorder(isolated_capture_dir, gui_queue)
        page = FakePage("page-001")
        frame = FakeFrame("f1", page)

        raw_set_cookie = "sid=secret123; HttpOnly; SameSite=None; Secure\nprefs=dark; Path=/"
        raw_headers_text = (
            "HTTP/1.1 200 OK\r\n"
            "Set-Cookie: sid=secret123; HttpOnly; SameSite=None; Secure\r\n"
            "Set-Cookie: prefs=dark; Path=/\r\n\r\n"
        )
        assoc_cookies = [{"cookie": {"name": "sid", "value": "secret123"}, "blockedReasons": []}]
        blocked_cookies = [{"blockedReasons": ["SameSiteStrict"], "cookieLine": "blocked=1"}]
        exempted_cookies = [{"cookie": {"name": "ex", "value": "1"}, "exemptionReason": "TPCD"}]
        client_sec = {"initiatorIsSecureContext": True, "initiatorIPAddressSpace": "Public", "privateNetworkRequestPolicy": "BlockFromInsecureToMorePrivate"}

        recorder.attach_cdp_request("https://example.com/auth", "GET", "cdp-sec", {"type": "fetch"}, {"frameId": "FA"}, "page-001")
        recorder.attach_cdp_request_extra_info({
            "requestId": "cdp-sec",
            "headers": {"Cookie": "sid=secret123", "Authorization": "Bearer secret-token"},
            "associatedCookies": assoc_cookies,
            "clientSecurityState": client_sec,
            "siteHasCookieInOtherPartition": True,
        })
        recorder.attach_cdp_response({"requestId": "cdp-sec", "response": _sample_cdp_response("https://example.com/auth")})
        recorder.attach_cdp_response_extra_info({
            "requestId": "cdp-sec",
            "statusCode": 200,
            "headers": {"Set-Cookie": raw_set_cookie},
            "headersText": raw_headers_text,
            "blockedCookies": blocked_cookies,
            "exemptedCookies": exempted_cookies,
            "resourceIPAddressSpace": "Public",
            "cookiePartitionKey": {"topLevelSite": "https://example.com", "hasCrossSiteAncestor": False},
            "cookiePartitionKeyOpaque": False,
        })
        req = FakeRequest("pw-sec", "https://example.com/auth", frame=frame, timing=_sample_pw_timing(), headers={"accept": "*/*"})
        recorder.handle_request(req, "page-001")
        recorder.handle_response(FakeResponse(req, body=b"ok", headers={"content-type": "application/json"}))
        recorder.handle_request_finished(req)

        rows = _read_manifest(storage, recorder)
        assert len(rows) == 1
        row = rows[0]
        assert row["extra_request_headers"]["Cookie"] == "sid=secret123"
        assert row["extra_request_headers"]["Authorization"] == "Bearer secret-token"
        assert row["extra_request_metadata"]["associated_cookies"] == assoc_cookies
        assert row["extra_request_metadata"]["client_security_state"] == client_sec
        assert row["extra_request_metadata"]["site_has_cookie_in_other_partition"] is True
        assert row["extra_response_headers"]["Set-Cookie"] == raw_set_cookie
        assert row["extra_response_headers_text"] == raw_headers_text
        rmeta = row["extra_response_metadata"]
        assert rmeta["set_cookie_list"] == [
            "sid=secret123; HttpOnly; SameSite=None; Secure",
            "prefs=dark; Path=/",
        ]
        assert rmeta["blocked_cookies"] == blocked_cookies
        assert rmeta["exempted_cookies"] == exempted_cookies
        assert rmeta["resource_ip_address_space"] == "Public"
        assert rmeta["cookie_partition_key"] == {"topLevelSite": "https://example.com", "hasCrossSiteAncestor": False}
        assert rmeta["cookie_partition_key_opaque"] is False
        assert "Authorization" not in row["request_headers"]
        assert "Cookie" not in row["request_headers"]
        assert "Set-Cookie" not in row["response_headers"]

    def test_orphan_buffers_evict_fifo_at_4096(self, isolated_capture_dir, gui_queue):
        recorder, _, _ = _make_recorder(isolated_capture_dir, gui_queue)
        cap = recorder._max_pending_extra_info
        assert cap == 4096

        for i in range(cap + 10):
            rid = f"orph-{i}"
            recorder.attach_cdp_request_extra_info({"requestId": rid, "headers": {"X-Idx": str(i)}})
            recorder.attach_cdp_response_extra_info({"requestId": rid, "headers": {"X-Idx": str(i)}})

        assert len(recorder._pending_extra_req) == cap
        assert len(recorder._pending_extra_resp) == cap
        # Earliest 10 evicted (FIFO); newest retained
        for i in range(10):
            assert (f"orph-{i}", 0) not in recorder._pending_extra_req
            assert (f"orph-{i}", 0) not in recorder._pending_extra_resp
        assert ("orph-10", 0) in recorder._pending_extra_req
        assert ("orph-10", 0) in recorder._pending_extra_resp
        assert (f"orph-{cap + 9}", 0) in recorder._pending_extra_req
        assert (f"orph-{cap + 9}", 0) in recorder._pending_extra_resp

    def test_lifecycle_cleanup_seal_prepare_page_close_and_reconcile(self, isolated_capture_dir, gui_queue, tmp_path):
        recorder, storage, cfg = _make_recorder(isolated_capture_dir, gui_queue, cdp_only_grace_sec=0.0)
        page = FakePage("page-close")
        frame = FakeFrame("f1", page)

        # Populate active + pending + orphan entries on page-close
        recorder.attach_cdp_request("https://example.com/act", "GET", "cdp-act", {}, {"frameId": "FA"}, "page-close")
        recorder.attach_cdp_response({"requestId": "cdp-act", "response": _sample_cdp_response("https://example.com/act")})
        req = FakeRequest("pw-act", "https://example.com/act", frame=frame, timing=_sample_pw_timing())
        recorder.handle_request(req, "page-close")
        recorder.handle_response(FakeResponse(req, body=b"x"))
        assert "cdp-act" in recorder._active_hop_index

        recorder.attach_cdp_request("https://example.com/pend", "GET", "cdp-pend", {}, {"frameId": "FA"}, "page-close")
        recorder.handle_page_close("page-close")
        assert "cdp-act" not in recorder._active_hop_index
        assert "cdp-act" not in recorder._cdp_cur_hop
        assert "cdp-pend" not in recorder._cdp_cur_hop

        # Reconcile cleans hop state
        recorder.attach_cdp_request("https://example.com/rec", "GET", "cdp-rec", {}, {"frameId": "FA"}, "page-002")
        recorder.attach_cdp_request_extra_info({"requestId": "cdp-rec", "headers": {"Cookie": "r=1"}})
        recorder.attach_cdp_loading_finished("cdp-rec", encoded_data_length=10)
        recorder.reconcile_cdp_only(now=time.monotonic() + 10.0)
        assert "cdp-rec" not in recorder._cdp_cur_hop
        assert "cdp-rec" not in recorder._cdp_extra_req_cursor

        # Leave orphans and verify seal_and_flush clears all 6 dicts
        recorder.attach_cdp_request_extra_info({"requestId": "o1", "headers": {"Cookie": "1"}})
        recorder.attach_cdp_response_extra_info({"requestId": "o2", "headers": {"Set-Cookie": "2"}})
        recorder.seal_and_flush()
        for name in (
            "_cdp_cur_hop",
            "_cdp_extra_req_cursor",
            "_cdp_extra_resp_cursor",
            "_pending_extra_req",
            "_pending_extra_resp",
            "_active_hop_index",
        ):
            assert getattr(recorder, name) == {}

        # Repopulate and verify prepare_next_session clears all 6 dicts
        recorder._cdp_cur_hop["x"] = 1
        recorder._cdp_extra_req_cursor["x"] = 1
        recorder._cdp_extra_resp_cursor["x"] = 1
        recorder._pending_extra_req[("x", 0)] = {}
        recorder._pending_extra_resp[("x", 0)] = {}
        recorder._active_hop_index["x"] = 0
        next_dir = str(tmp_path / "next_cap")
        recorder.prepare_next_session(StorageManager(next_dir, cfg=cfg))
        for name in (
            "_cdp_cur_hop",
            "_cdp_extra_req_cursor",
            "_cdp_extra_resp_cursor",
            "_pending_extra_req",
            "_pending_extra_resp",
            "_active_hop_index",
        ):
            assert getattr(recorder, name) == {}
        recorder.seal_and_flush()

    def test_browser_manager_subscribes_extrainfo_and_forwards_redirect_without_initiator(self, isolated_capture_dir, gui_queue):
        from browser_manager import BrowserManager

        recorder, _, cfg = _make_recorder(isolated_capture_dir, gui_queue)
        listeners = {}

        class _FakeCDP:
            def on(self, name, cb):
                listeners[name] = cb

            def send(self, method, params=None):
                return {}

        class _FakeContext:
            def new_cdp_session(self, page):
                return _FakeCDP()

        bm = BrowserManager.__new__(BrowserManager)
        bm.cfg = cfg
        bm.context = _FakeContext()
        bm.cdp_sessions = {}
        bm.recorder = recorder
        bm._cdp_req_sequences = {}
        bm._resolve_dialog_policy = lambda: "auto_dismiss"
        bm._start_screencast_on_page = lambda page_id, cdp: None
        bm._on_cdp_target_attached = lambda page_id, event: None
        bm._on_cdp_target_detached = lambda page_id, event: None
        bm._emit_worker_event = lambda page_id, payload: None

        bm._attach_cdp_session(FakePage("page-001"), "page-001")
        assert "Network.requestWillBeSentExtraInfo" in listeners
        assert "Network.responseReceivedExtraInfo" in listeners

        # Redirect event missing initiator MUST still be forwarded instead of dropped
        bm._on_cdp_request(
            {
                "requestId": "cdp-no-init",
                "request": {"url": "https://example.com/hop1", "method": "GET", "headers": {}},
                "frameId": "FA",
                "redirectHasExtraInfo": False,
                "redirectResponse": {"url": "https://example.com/hop0", "status": 302, "headers": {}},
            },
            "page-001",
        )
        assert "cdp-no-init" in recorder.pending_cdp
        assert recorder.pending_cdp["cdp-no-init"].initiator == {}
        assert recorder.pending_cdp["cdp-no-init"].hop_index == 1

        # Registered ExtraInfo callbacks forward directly to recorder (cursor skipped to hop 1)
        listeners["Network.requestWillBeSentExtraInfo"]({"requestId": "cdp-no-init", "headers": {"Cookie": "x=1"}})
        listeners["Network.responseReceivedExtraInfo"]({"requestId": "cdp-no-init", "statusCode": 200, "headers": {"Set-Cookie": "y=2"}})
        assert recorder.pending_cdp["cdp-no-init"].extra_request_headers == {"Cookie": "x=1"}
        assert recorder.pending_cdp["cdp-no-init"].extra_response_headers == {"Set-Cookie": "y=2"}

