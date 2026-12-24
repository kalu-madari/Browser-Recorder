"""Unit tests for StorageManager v2 contract, exclusivity, sticky errors, duration, and idempotent finalize."""

import builtins
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from config import AppConfig
from models import (
    DOMSnapshotRecord,
    DownloadRecord,
    InteractionRecord,
    MutationRecord,
    NavigationRecord,
    ResourceRecord,
    SCHEMA_VERSION,
    SessionFinalizeResult,
    StorageWriteResult,
    TransactionState,
    WebSocketFrame,
    WebSocketState,
)
from storage import StorageManager


pytestmark = pytest.mark.unit


def _make_txn(seq: int = 1, url: str = "http://example.com/a", error: str = None) -> TransactionState:
    return TransactionState(
        id=f"req-{seq}",
        sequence=seq,
        url=url,
        method="GET",
        request_headers={"accept": "*/*"},
        request_time="2026-01-01T00:00:00Z",
        resource_type="xhr",
        page_id="page-1",
        frame_id="frame-1",
        frame_url="http://example.com/",
        response_time=None if error else "2026-01-01T00:00:01Z",
        status=None if error else 200,
        status_text=None if error else "OK",
        error=error,
        completed=True,
        completion_time="2026-01-01T00:00:01Z",
    )


class TestSessionExclusivity:
    def test_same_second_sessions_get_unique_directories(self, isolated_capture_dir: str) -> None:
        s1 = StorageManager(isolated_capture_dir)
        s2 = StorageManager(isolated_capture_dir)
        assert s1.session_id != s2.session_id
        assert s1.capture_dir != s2.capture_dir
        assert Path(s1.capture_dir).is_dir()
        assert Path(s2.capture_dir).is_dir()

    def test_existing_capture_dir_raises_file_exists_error(self, isolated_capture_dir: str, monkeypatch) -> None:
        fixed_dt = datetime(2026, 1, 2, 3, 4, 5, 123456)

        class _FixedDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return fixed_dt

        class _FixedUUID:
            hex = "deadbeef12345678"

        import storage as storage_mod

        monkeypatch.setattr(storage_mod, "datetime", _FixedDateTime)
        monkeypatch.setattr(storage_mod.uuid, "uuid4", lambda: _FixedUUID())

        first = StorageManager(isolated_capture_dir)
        assert Path(first.capture_dir).is_dir()

        with pytest.raises(FileExistsError):
            StorageManager(isolated_capture_dir)

    def test_init_files_uses_exclusive_create(self, isolated_capture_dir: str) -> None:
        mgr = StorageManager(isolated_capture_dir)
        manifest = Path(mgr.manifest_path)
        manifest.write_text('{"sentinel": true}\n', encoding="utf-8")

        with pytest.raises(FileExistsError):
            mgr.init_files()

        assert manifest.read_text(encoding="utf-8") == '{"sentinel": true}\n'


class TestSchemaV2AndManifest:
    def test_session_json_and_manifest_emit_schema_version_2(self, isolated_capture_dir: str) -> None:
        mgr = StorageManager(isolated_capture_dir)
        session_data = json.loads(Path(mgr.session_path).read_text(encoding="utf-8"))
        assert session_data["schema_version"] == SCHEMA_VERSION == 3
        assert session_data["session_status"] == "OK"
        assert session_data["storage_errors"] == []
        assert session_data["has_required_write_failure"] is False

        assert Path(mgr.manifest_path).read_text(encoding="utf-8") == ""

        txn = _make_txn(seq=1)
        res = mgr.finalize_transaction(txn)
        assert isinstance(res, StorageWriteResult)
        assert res.ok is True
        assert res.required is True

        assert mgr.flush_handles().ok is True
        lines = Path(mgr.manifest_path).read_text(encoding="utf-8").splitlines()
        assert len(lines) == 1
        rec = json.loads(lines[0])
        assert rec["schema_version"] == SCHEMA_VERSION == 3
        assert rec["sequence"] == 1
        assert rec["body_status"] == "PENDING"
        assert "failure_group_id" in rec
        assert "failure_ambiguity" in rec
        assert "post_data_sha256" in rec
        assert "collision_candidates" in rec


class TestConfigInjectionAndSanitization:
    def test_cfg_override_max_resource_size_policy_skip_does_not_pollute_errors(
        self, isolated_capture_dir: str
    ) -> None:
        cfg = AppConfig(max_resource_size=8, max_dom_snapshot_size=10)
        mgr = StorageManager(isolated_capture_dir, cfg=cfg)

        skip_res = mgr.save_resource(1, b"123456789", ".txt")
        assert isinstance(skip_res, StorageWriteResult)
        assert skip_res.ok is False
        assert skip_res.required is False
        assert skip_res.error == "exceeded max_resource_size"
        assert mgr.storage_errors == []
        assert mgr.has_required_write_failure is False
        assert mgr.required_failure_count == 0
        assert mgr.last_write_result is None or mgr.last_write_result.error != "exceeded max_resource_size"

        final = mgr.finalize()
        assert final.ok is True
        assert final.session_status == "OK"
        assert final.storage_errors == []

        session_data = json.loads(Path(mgr.session_path).read_text(encoding="utf-8"))
        assert session_data["storage_errors"] == []
        assert session_data["has_required_write_failure"] is False

    def test_cfg_override_max_dom_snapshot_size(self, isolated_capture_dir: str) -> None:
        cfg = AppConfig(max_dom_snapshot_size=5)
        mgr = StorageManager(isolated_capture_dir, cfg=cfg)
        rec = DOMSnapshotRecord(
            snapshot_id="",
            page_id="CON.txt",
            frame_id="AUX",
            url="http://example.com/",
            timestamp="2026-01-01T00:00:00Z",
            reason="load",
            title="Test",
            html_path="",
            html_sha256="",
            html_size=0,
        )
        res = mgr.save_dom_snapshot(rec, b"0123456789")
        assert res.ok is True
        assert rec.truncated is True
        assert rec.html_path == ""

    def test_save_resource_sanitizes_extension_and_writes_metadata(self, isolated_capture_dir: str) -> None:
        mgr = StorageManager(isolated_capture_dir)
        res = mgr.save_resource(7, b"hello", ".exe\r\n")
        assert res.ok is True
        assert res.required is True
        assert res.path == "resources/000007.bin"
        assert res.bytes_written == 5
        assert res.sha256 is not None and len(res.sha256) == 64
        assert (Path(mgr.capture_dir) / res.path).read_bytes() == b"hello"

    def test_sanitizes_windows_reserved_names_in_body_ws_and_dom_paths(
        self, isolated_capture_dir: str
    ) -> None:
        mgr = StorageManager(isolated_capture_dir)

        body_res = mgr.save_request_body("CON.txt", b"payload")
        assert body_res.ok is True
        assert body_res.path == "request_bodies/_CON.txt_request.bin"
        assert body_res.bytes_written == 7
        assert body_res.sha256 is not None
        assert (Path(mgr.capture_dir) / body_res.path).read_bytes() == b"payload"

        ws_res = mgr.save_websocket_frame("NUL:stream", 1, b"hi", True)
        assert ws_res.ok is True
        assert ws_res.path == "websocket/NUL_stream/000001.txt"
        assert ws_res.bytes_written == 2
        assert ws_res.sha256 is not None
        assert (Path(mgr.capture_dir) / ws_res.path).read_bytes() == b"hi"

        ws_res_reserved = mgr.save_websocket_frame("NUL.stream", 2, b"ok", True)
        assert ws_res_reserved.ok is True
        assert ws_res_reserved.path == "websocket/_NUL.stream/000002.txt"

        dom_rec = DOMSnapshotRecord(
            snapshot_id="",
            page_id="PRN.html",
            frame_id="COM1.ads",
            url="http://example.com/",
            timestamp="2026-01-01T00:00:00Z",
            reason="load",
            title="Test",
            html_path="",
            html_sha256="",
            html_size=0,
        )
        dom_res = mgr.save_dom_snapshot(dom_rec, b"<html>ok</html>")
        assert dom_res.ok is True
        assert dom_rec.html_path == "dom/_PRN.html/_COM1.ads/000001.html"
        assert (Path(mgr.capture_dir) / dom_rec.html_path).read_bytes() == b"<html>ok</html>"

    def test_dom_snapshot_colliding_sanitized_ids_do_not_overwrite(
        self, isolated_capture_dir: str
    ) -> None:
        mgr = StorageManager(isolated_capture_dir)
        rec1 = DOMSnapshotRecord(
            snapshot_id="",
            page_id="a:b",
            frame_id="f/1",
            url="http://example.com/1",
            timestamp="2026-01-01T00:00:00Z",
            reason="load",
            title="One",
            html_path="",
            html_sha256="",
            html_size=0,
        )
        rec2 = DOMSnapshotRecord(
            snapshot_id="",
            page_id="a/b",
            frame_id="f:1",
            url="http://example.com/2",
            timestamp="2026-01-01T00:00:01Z",
            reason="load",
            title="Two",
            html_path="",
            html_sha256="",
            html_size=0,
        )
        assert mgr.save_dom_snapshot(rec1, b"<html>one</html>").ok is True
        assert mgr.save_dom_snapshot(rec2, b"<html>two</html>").ok is True
        assert rec1.html_path == "dom/a_b/f_1/000001.html"
        assert rec2.html_path == "dom/a_b/f_1/000002.html"
        assert (Path(mgr.capture_dir) / rec1.html_path).read_bytes() == b"<html>one</html>"
        assert (Path(mgr.capture_dir) / rec2.html_path).read_bytes() == b"<html>two</html>"

    @pytest.mark.parametrize(
        "bad_id",
        ["not-a-number", "-1", "0", "000000", "000001\n", " 1 ", True, False, 0],
    )
    def test_save_dom_snapshot_rejects_non_numeric_snapshot_id_as_write_failure(
        self, isolated_capture_dir: str, bad_id
    ) -> None:
        mgr = StorageManager(isolated_capture_dir)
        rec = DOMSnapshotRecord(
            snapshot_id=bad_id,
            page_id="page-1",
            frame_id="frame-1",
            url="http://example.com/",
            timestamp="2026-01-01T00:00:00Z",
            reason="load",
            title="Bad",
            html_path="",
            html_sha256="",
            html_size=0,
        )
        res = mgr.save_dom_snapshot(rec, b"<html>bad</html>")
        assert res.ok is False
        assert res.required is True
        assert mgr.has_required_write_failure is True
        assert repr(bad_id) in (res.error or "")


class TestStickyErrorsAndFinalize:
    def test_required_manifest_write_failure_is_sticky_and_fails_finalize(
        self, isolated_capture_dir: str, monkeypatch
    ) -> None:
        mgr = StorageManager(isolated_capture_dir)
        real_open = builtins.open

        def _failing_open(file, mode="r", *args, **kwargs):
            if str(file) == mgr.manifest_path and "a" in mode:
                raise OSError("simulated disk full on manifest")
            return real_open(file, mode, *args, **kwargs)

        monkeypatch.setattr(builtins, "open", _failing_open)

        res = mgr.finalize_transaction(_make_txn(seq=1))
        assert res.ok is False
        assert res.required is True
        assert mgr.has_required_write_failure is True
        assert mgr.required_failure_count == 1
        assert any("simulated disk full on manifest" in e for e in mgr.storage_errors)

        # Subsequent healthy write must NOT clear sticky failure flag
        monkeypatch.setattr(builtins, "open", real_open)
        ok_res = mgr.finalize_transaction(_make_txn(seq=2))
        assert ok_res.ok is True
        assert mgr.has_required_write_failure is True

        final = mgr.finalize(session_status_override="OK")
        assert isinstance(final, SessionFinalizeResult)
        assert final.ok is False
        assert final.session_status == "FAILED_STORAGE"
        assert final.required_failures == 1
        assert final.already_finalized is False

        session_data = json.loads(Path(mgr.session_path).read_text(encoding="utf-8"))
        assert session_data["session_status"] == "FAILED_STORAGE"
        assert session_data["has_required_write_failure"] is True
        assert session_data["storage_errors"]

    def test_non_required_log_write_failure_does_not_fail_finalize(
        self, isolated_capture_dir: str, monkeypatch
    ) -> None:
        mgr = StorageManager(isolated_capture_dir)
        real_open = builtins.open

        def _failing_log_open(file, mode="r", *args, **kwargs):
            if str(file) == mgr.network_log_path and "a" in mode:
                raise OSError("simulated log failure")
            return real_open(file, mode, *args, **kwargs)

        monkeypatch.setattr(builtins, "open", _failing_log_open)

        res = mgr.finalize_transaction(_make_txn(seq=1))
        assert res.ok is True
        assert res.required is True
        assert mgr.has_required_write_failure is False
        assert mgr.required_failure_count == 0
        assert any("simulated log failure" in e for e in mgr.storage_errors)

        final = mgr.finalize()
        assert final.ok is True
        assert final.session_status == "OK"
        assert final.required_failures == 0
        assert any("simulated log failure" in e for e in final.storage_errors)
        session_data = json.loads(Path(mgr.session_path).read_text(encoding="utf-8"))
        assert any("Summary write error" in e for e in session_data["storage_errors"])

    def test_duration_over_24_hours_and_idempotent_finalize(
        self, isolated_capture_dir: str
    ) -> None:
        mgr = StorageManager(isolated_capture_dir)
        mgr.session_start = datetime.now() - timedelta(hours=26, minutes=5, seconds=3)

        first = mgr.finalize()
        second = mgr.finalize()

        assert first.ok is True
        assert first.already_finalized is False
        assert second.ok is True
        assert second.already_finalized is True
        assert second.session_status == first.session_status
        assert second.capture_dir == first.capture_dir
        assert second.required_failures == first.required_failures

        log_text = Path(mgr.network_log_path).read_text(encoding="utf-8")
        assert log_text.count("SESSION SUMMARY") == 1
        assert "26:05:03" in log_text or "26:05:04" in log_text

    def test_other_writers_return_storage_write_result(self, isolated_capture_dir: str) -> None:
        mgr = StorageManager(isolated_capture_dir)

        nav = NavigationRecord(
            navigation_id="n1",
            page_id="p1",
            frame_id="f1",
            timestamp="2026-01-01T00:00:00Z",
            from_url=None,
            to_url="http://example.com/",
            type="main",
            reason="goto",
            status=200,
            success=True,
            document_request_sequence=1,
            dom_snapshot_id=None,
        )
        assert mgr.save_navigation_record(nav).ok is True

        inter = InteractionRecord(
            interaction_id="i1",
            sequence=1,
            page_id="p1",
            frame_id="f1",
            timestamp="2026-01-01T00:00:00Z",
            event_type="click",
            target_tag="BUTTON",
            target_selector="#btn",
        )
        assert mgr.save_interaction_record(inter).ok is True

        mut = MutationRecord(
            mutation_id="m1",
            sequence=1,
            page_id="p1",
            frame_id="f1",
            timestamp="2026-01-01T00:00:00Z",
            mutations=[],
        )
        assert mgr.save_mutation_record(mut).ok is True

        dl = DownloadRecord(
            download_id="d1",
            sequence=1,
            page_id="p1",
            frame_id="f1",
            timestamp="2026-01-01T00:00:00Z",
            url="http://example.com/file.zip",
            suggested_filename="file.zip",
        )
        assert mgr.save_download_record(dl).ok is True

        ws = WebSocketState(
            id="ws1",
            page_id="p1",
            url="ws://example.com/sock",
            created_time="2026-01-01T00:00:00Z",
        )
        frame = WebSocketFrame(
            sequence=1,
            websocket_id="ws1",
            timestamp="2026-01-01T00:00:00Z",
            direction="received",
            payload_type="text",
            payload_size=2,
            payload="hi",
        )
        assert mgr.write_websocket_state(ws).ok is True
        assert mgr.write_websocket_frame(ws, frame).ok is True
