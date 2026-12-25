"""Honesty, dead-flag absence, and cfg-injection regression tests (REC-13, I-06)."""

import ast
import dataclasses
import queue
from pathlib import Path
from typing import List

import pytest

import browser_manager as bm_mod
import config as config_mod
import network_recorder as nr_mod
import record_cli
import storage as storage_mod
from recorder_tests.conftest import FakePage


_REPO_ROOT = Path(__file__).resolve().parent.parent

_DEAD_FLAGS = frozenset(
    {
        "save_headers",
        "save_initiators",
        "save_images",
        "save_fonts",
        "save_media",
        "enable_har",
        "enable_screenshots",
        "record_text_input_values",
    }
)

_EXPECTED_COMMITTED_FIELDS = frozenset(
    {
        "output_dir",
        "max_resource_size",
        "max_dom_snapshot_size",
        "max_request_body_size",
        "max_ws_frame_size",
        "max_persist_queue_items",
        "max_persist_queue_bytes",
        "save_response_bodies",
        "save_request_bodies",
        "save_cookies",
        "enable_dedup",
        "enable_cdp",
        "enable_dom_snapshots",
        "enable_interactions",
        "enable_console_capture",
        "enable_dialog_capture",
        "dialog_policy",
        "enable_web_storage_capture",
        "enable_indexeddb_capture",
        "enable_indexeddb_mutations",
        "enable_cache_storage_capture",
        "enable_cache_storage_bodies",
        "enable_live_cookies",
        "max_indexeddb_size",
        "max_idb_binary_bytes",
        "max_idb_mutations",
        "max_cache_storage_body_size",
        "max_cache_storage_bytes",
        "enable_sse_capture",
        "enable_worker_capture",
        "enable_messaging_capture",
        "enable_webrtc_capture",
        "screenshot_mode",
        "screenshot_format",
        "screenshot_interval_ms",
        "max_screenshots",
        "max_screenshot_bytes",
        "enable_screencast",
        "screencast_format",
        "screencast_quality",
        "screencast_every_nth_frame",
        "max_screencast_frames",
        "max_screencast_bytes",
        "enable_timing_capture",
        "enable_env_metadata",
        "enable_stealth_mode",
        "headless",
        "extension_path",
        "user_data_dir",
    }
)

_OPTIONAL_MAIN_CHROME_WIP_FIELDS = frozenset({"browser_mode", "chrome_channel"})


def _find_global_config_refs_in_class(
    path: Path, class_name: str, *, allow_in_init: bool
) -> List[str]:
    """Return 'lineno: expr' for any global `config` name reference inside class methods."""
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    violations: List[str] = []

    cls_node = next(
        n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == class_name
    )
    for item in cls_node.body:
        if not isinstance(item, ast.FunctionDef):
            continue
        if allow_in_init and item.name == "__init__":
            # Still forbid attribute writes on global `config.<attr>` inside __init__.
            for node in ast.walk(item):
                if (
                    isinstance(node, ast.Attribute)
                    and isinstance(node.value, ast.Name)
                    and node.value.id == "config"
                ):
                    violations.append(f"{path.name}:{node.lineno}: config.{node.attr}")
            continue
        for node in ast.walk(item):
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "config"
            ):
                violations.append(f"{path.name}:{node.lineno}: config.{node.attr}")
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id in ("getattr", "setattr", "delattr")
                and node.args
                and isinstance(node.args[0], ast.Name)
                and node.args[0].id == "config"
            ):
                violations.append(f"{path.name}:{node.lineno}: {node.func.id}(config, ...)")
    return violations


@pytest.mark.unit
def test_dead_flags_removed_and_all_fields_accounted() -> None:
    field_names = {f.name for f in dataclasses.fields(config_mod.AppConfig)}
    assert not (field_names & _DEAD_FLAGS), f"Dead flags still present: {field_names & _DEAD_FLAGS}"
    assert _EXPECTED_COMMITTED_FIELDS <= field_names
    extra = field_names - _EXPECTED_COMMITTED_FIELDS
    assert extra <= _OPTIONAL_MAIN_CHROME_WIP_FIELDS, f"Unexpected AppConfig fields: {extra}"
    assert len(field_names) in (49, 51)


@pytest.mark.unit
def test_appconfig_documents_unredacted_and_l02() -> None:
    doc = config_mod.AppConfig.__doc__ or ""
    low = doc.lower()
    assert "unredacted" in low
    assert "passwords" in low
    assert "tokens" in low
    assert "cookies" in low
    assert "post_data_sha256" in doc
    assert "save_request_bodies=False" in doc
    assert "L-02" in doc
    assert "har export and screenshot capture are not implemented" not in low
    for dead_flag in _DEAD_FLAGS:
        assert dead_flag in doc, f"Removed flag {dead_flag!r} missing from AppConfig docstring"


@pytest.mark.unit
def test_main_chrome_helpers_preserved() -> None:
    field_names = {f.name for f in dataclasses.fields(config_mod.AppConfig)}
    if "browser_mode" not in field_names:
        pytest.skip("Unstaged main_chrome WIP not present in clean HEAD checkout")
    assert callable(config_mod.chrome_user_data_dir)
    assert callable(config_mod.find_chrome_executable)
    assert "browser_mode" in field_names
    assert "chrome_channel" in field_names


@pytest.mark.unit
def test_no_global_config_reads_outside_init_fallback() -> None:
    bm_violations = _find_global_config_refs_in_class(
        _REPO_ROOT / "browser_manager.py", "BrowserManager", allow_in_init=True
    )
    assert not bm_violations, f"Global config refs in BrowserManager: {bm_violations}"

    gui_violations = _find_global_config_refs_in_class(
        _REPO_ROOT / "gui.py", "AppGUI", allow_in_init=True
    )
    assert not gui_violations, f"Global config refs in AppGUI: {gui_violations}"

    # Verify record_cli.main() never mutates config.config.<attr>.
    cli_path = _REPO_ROOT / "record_cli.py"
    cli_tree = ast.parse(cli_path.read_text(encoding="utf-8"), filename=str(cli_path))
    main_fn = next(
        n for n in cli_tree.body if isinstance(n, ast.FunctionDef) and n.name == "main"
    )
    cli_mutations: List[str] = []
    for node in ast.walk(main_fn):
        if isinstance(node, (ast.Assign, ast.AugAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for t in targets:
                if (
                    isinstance(t, ast.Attribute)
                    and isinstance(t.value, ast.Attribute)
                    and t.value.attr == "config"
                    and isinstance(t.value.value, ast.Name)
                    and t.value.value.id == "config"
                ):
                    cli_mutations.append(f"record_cli.py:{t.lineno}: config.config.{t.attr} = ...")
    assert not cli_mutations, f"Global config mutations in record_cli.main(): {cli_mutations}"


@pytest.mark.unit
def test_browser_manager_ignores_opposite_global_config(
    isolated_capture_dir: str,
    gui_queue: queue.Queue,
) -> None:
    orig_cdp = config_mod.config.enable_cdp
    orig_dom = config_mod.config.enable_dom_snapshots
    orig_int = config_mod.config.enable_interactions
    try:
        config_mod.config.enable_cdp = True
        config_mod.config.enable_dom_snapshots = True
        config_mod.config.enable_interactions = True

        cfg = config_mod.AppConfig(
            output_dir=isolated_capture_dir,
            enable_cdp=False,
            enable_dom_snapshots=False,
            enable_interactions=False,
        )
        storage = storage_mod.StorageManager(isolated_capture_dir, cfg=cfg)
        recorder = nr_mod.NetworkRecorder(storage, gui_queue, cfg=cfg)
        bm = bm_mod.BrowserManager(recorder, gui_queue, cfg=cfg)

        assert bm.cfg.enable_cdp is False
        assert bm.cfg.enable_dom_snapshots is False
        assert bm.cfg.enable_interactions is False

        page = FakePage("page-001")
        bm.on_page(page)

        queued_actions = []
        while not bm.command_queue.empty():
            queued_actions.append(bm.command_queue.get_nowait().get("action"))
        assert "attach_cdp" not in queued_actions
    finally:
        config_mod.config.enable_cdp = orig_cdp
        config_mod.config.enable_dom_snapshots = orig_dom
        config_mod.config.enable_interactions = orig_int


@pytest.mark.unit
def test_record_cli_does_not_mutate_global_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snapshot_fields = (
        "output_dir",
        "headless",
        "browser_mode",
        "enable_cdp",
        "enable_dom_snapshots",
        "enable_interactions",
        "extension_path",
        "user_data_dir",
    )
    before = {k: getattr(config_mod.config, k) for k in snapshot_fields}
    seen = {}

    class _FakeBM:
        def __init__(self, recorder, control_q, start_url=None, browser_mode=None, cfg=None):
            seen["cfg"] = cfg
            self._control_q = control_q
            self._alive = False

        def start(self):
            self._alive = True
            self._control_q.put({"type": "STATE", "state": "READY"})

        def is_alive(self):
            return self._alive

        def stop(self):
            self._alive = False

        def join(self, timeout=None):
            return None

        def drain_pending_terminal_states(self):
            return []

    monkeypatch.setattr(bm_mod, "BrowserManager", _FakeBM)
    out = tmp_path / "cli_out"
    rc = record_cli.main(
        [
            "--url",
            "http://example.com",
            "--output-dir",
            str(out),
            "--duration",
            "0.0",
            "--headed",
            "--no-cdp",
            "--no-dom",
            "--no-interactions",
        ]
    )
    assert rc == 0
    injected = seen["cfg"]
    assert injected is not None
    assert injected.headless is False
    assert injected.enable_cdp is False
    assert injected.enable_dom_snapshots is False
    assert injected.enable_interactions is False
    after = {k: getattr(config_mod.config, k) for k in snapshot_fields}
    assert after == before
