"""Live Playwright and unit tests for Phase 07-01 (DOM-01..DOM-04).

Covers:
- DOM-01: Idle (250 ms), visibilitychange/unload, and pre-SPA mutation flushing.
- DOM-02: Bounded rich childList HTML previews (4 KB/node, 16 KB/mutation) and
  attribute/characterData old values (2 KB cap + truncated flag).
- DOM-03: Expanded interaction events and 100 ms leading/trailing throttling.
- DOM-04: Keyboard modifiers/key_code/repeat, clipboard_data (64 KB cap),
  contenteditable target_value, and file input metadata.
- Accurate PersistenceWorker estimated_bytes for rich mutations & interactions.
"""

import http.server
import json
import queue
import socketserver
import threading
import time
from pathlib import Path

import pytest

import browser_manager as bm_mod
from config import AppConfig
from models import InteractionRecord
from network_recorder import NetworkRecorder, finalize_capture_session
from storage import StorageManager


_TEST_HTML = """<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>DOM v2 Test</title></head>
<body>
  <div id="container"><p id="bye">goodbye</p></div>
  <div id="attr-target" data-x="init"></div>
  <div id="text-target">init-text</div>
  <button id="btn" type="button">ClickMe</button>
  <input id="txt-input" type="text" value="">
  <div id="ce" contenteditable="true">hello editable</div>
  <input id="file-input" type="file">
  <div id="copy-src">COPY_THIS_SECRET_TEXT</div>
  <div id="drag-zone" style="width:120px;height:80px;">zone</div>
</body>
</html>
"""


class _QuietHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = _TEST_HTML.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        return


class _ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


def _start_server():
    server = _ThreadingHTTPServer(("127.0.0.1", 0), _QuietHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port


def _read_jsonl(path: Path):
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def _wait_ready(ctrl_q: queue.Queue, timeout: float = 20.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            msg = ctrl_q.get(timeout=0.2)
            if msg.get("state") == "READY":
                return True
            if msg.get("state") == "ERROR":
                raise AssertionError(f"Browser error: {msg.get('error')}")
        except queue.Empty:
            pass
    return False


def _run_eval(bm, js: str, wait_s: float = 0.0):
    bm._enqueue_command({"action": "evaluate", "js": js}, critical=True)
    if wait_s > 0:
        time.sleep(wait_s)


def _make_cfg(tmp_path: Path) -> AppConfig:
    return AppConfig(
        output_dir=str(tmp_path / "captures"),
        headless=True,
        browser_mode="isolated",
        extension_path="",
        user_data_dir=str(tmp_path / "_ud"),
        enable_dom_snapshots=False,
        enable_interactions=True,
    )


@pytest.mark.unit
def test_interaction_record_backward_compat_defaults():
    rec = InteractionRecord(
        interaction_id="int-1",
        sequence=1,
        page_id="page-001",
        frame_id="frame-001",
        timestamp="2026-12-24T00:00:00",
        event_type="click",
        target_tag="button",
        target_selector="button#go",
    )
    d = rec.to_dict()
    assert d["modifiers"] is None
    assert d["key_code"] is None
    assert d["repeat"] is None
    assert d["clipboard_data"] is None
    assert d["files"] is None


@pytest.mark.unit
def test_estimated_bytes_reflects_large_payload(tmp_path):
    cfg = _make_cfg(tmp_path)
    storage = StorageManager(cfg.output_dir, cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg)
    recorder.start_recording()

    captured_tasks = []
    orig_submit = recorder.submit_storage_task

    def _spy(task):
        captured_tasks.append(task)
        return orig_submit(task)

    recorder.submit_storage_task = _spy
    ctrl_q: queue.Queue = queue.Queue(maxsize=32)
    bm = bm_mod.BrowserManager(recorder, ctrl_q, browser_mode="isolated", cfg=cfg)

    class _DummyPage:
        _page_id = "page-001"

    class _DummyFrame:
        parent_frame = None

    source = {"page": _DummyPage(), "frame": _DummyFrame()}
    big_clip = "A" * 60000
    bm._handle_interaction(
        source,
        {
            "event_type": "paste",
            "target_tag": "input",
            "target_selector": "input#x",
            "clipboard_data": big_clip,
            "is_trusted": True,
        },
    )
    bm._handle_mutation(
        source,
        [
            {
                "type": "childList",
                "target_id": "1",
                "added_count": 1,
                "removed_count": 0,
                "added_html": ["<div>" + ("B" * 12000) + "</div>"],
                "removed_html": [],
                "truncated": True,
            }
        ],
    )
    recorder.seal_and_flush()
    storage.finalize()

    assert len(captured_tasks) == 2
    assert captured_tasks[0].kind == "interaction"
    assert captured_tasks[0].estimated_bytes >= 60000
    assert captured_tasks[1].kind == "mutation"
    assert captured_tasks[1].estimated_bytes >= 12000


@pytest.mark.integration
def test_idle_mutation_flush_and_rich_payloads(tmp_path):
    """DOM-01 & DOM-02: <50 mutations flush on 250ms idle timer with bounded previews/oldValues."""
    server, port = _start_server()
    cfg = _make_cfg(tmp_path)
    storage = StorageManager(cfg.output_dir, cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg)
    recorder.start_recording()
    ctrl_q: queue.Queue = queue.Queue(maxsize=64)
    bm = bm_mod.BrowserManager(
        recorder,
        ctrl_q,
        start_url=f"http://127.0.0.1:{port}/",
        browser_mode="isolated",
        cfg=cfg,
    )

    try:
        bm.start()
        assert _wait_ready(ctrl_q), "Browser did not reach READY state"
        time.sleep(1.5)

        # Trigger <50 JS mutations with ZERO clicks, then wait >250ms for idle flush.
        _run_eval(
            bm,
            """(() => {
                const c = document.getElementById('container');
                const small = document.createElement('span');
                small.id = 'small-add';
                small.textContent = 'hello';
                c.appendChild(small);

                const bye = document.getElementById('bye');
                if (bye) bye.remove();

                const big = document.createElement('div');
                big.id = 'big-add';
                big.textContent = 'Z'.repeat(5000);
                c.appendChild(big);

                // Single mutation via DocumentFragment exceeding 16KB total budget
                const frag = document.createDocumentFragment();
                for (let i = 0; i < 6; i++) {
                    const d = document.createElement('div');
                    d.textContent = String(i).repeat(3500);
                    frag.appendChild(d);
                }
                c.appendChild(frag);

                // Attribute mutation with >2KB old_val and new val
                const at = document.getElementById('attr-target');
                at.setAttribute('data-x', 'OLD_' + 'a'.repeat(3000));
                at.setAttribute('data-x', 'NEW_' + 'b'.repeat(3000));

                // CharacterData mutation with >2KB old_text and new text
                const tt = document.getElementById('text-target').firstChild;
                tt.nodeValue = 'TOLD_' + 'x'.repeat(3000);
                tt.nodeValue = 'TNEW_' + 'y'.repeat(3000);

                // Pre-SPA route change flush
                const spaNode = document.createElement('em');
                spaNode.textContent = 'before-spa';
                c.appendChild(spaNode);
                history.pushState({ step: 1 }, '', '/spa-step-1');
            })()""",
            wait_s=0.8,
        )

        result = finalize_capture_session(
            recorder, bm, storage, stop_browser=True, drain_timeout=5.0, join_timeout=15.0
        )
    finally:
        server.shutdown()
        server.server_close()

    assert result.ok is True, f"Finalize failed: {result.storage_errors}"

    rows = _read_jsonl(Path(storage.mutation_manifest_path))
    assert rows, "Expected mutations flushed automatically without any click"
    all_muts = [m for row in rows for m in row.get("mutations", [])]

    # Small added node HTML preview
    assert any(
        m.get("type") == "childList"
        and any("small-add" in h for h in m.get("added_html", []))
        for m in all_muts
    )
    # Removed node HTML preview
    assert any(
        m.get("type") == "childList"
        and any('id="bye"' in h for h in m.get("removed_html", []))
        for m in all_muts
    )
    # Single node > 4KB clipped + truncated=True
    big_muts = [
        m
        for m in all_muts
        if m.get("type") == "childList"
        and any("big-add" in h for h in m.get("added_html", []))
    ]
    assert big_muts
    assert len(big_muts[0]["added_html"][0]) <= 4096
    assert big_muts[0]["truncated"] is True

    # DocumentFragment > 16KB total budget capped + truncated=True
    frag_muts = [
        m for m in all_muts if m.get("type") == "childList" and m.get("added_count") == 6
    ]
    assert frag_muts
    total_html_len = sum(len(h) for h in frag_muts[0].get("added_html", []))
    assert total_html_len <= 16384
    assert frag_muts[0]["truncated"] is True

    # Pre-SPA mutation flushed
    assert any(
        m.get("type") == "childList"
        and any("before-spa" in h for h in m.get("added_html", []))
        for m in all_muts
    )

    # Attribute old_val & val capped at 2048 (second record carries OLD_ in oldValue
    # because MutationObserver delivers both records after synchronous writes).
    attr_muts = [
        m
        for m in all_muts
        if m.get("type") == "attributes"
        and m.get("attr") == "data-x"
        and (m.get("val") or "").startswith("NEW_")
    ]
    assert len(attr_muts) >= 2
    assert (attr_muts[-1]["old_val"] or "").startswith("OLD_")
    assert len(attr_muts[-1]["old_val"]) == 2048
    assert len(attr_muts[-1]["val"]) == 2048
    assert attr_muts[-1]["truncated"] is True

    # CharacterData old_text & text capped at 2048
    cd_muts = [
        m
        for m in all_muts
        if m.get("type") == "characterData"
        and (m.get("text") or "").startswith("TNEW_")
    ]
    assert len(cd_muts) >= 2
    assert (cd_muts[-1]["old_text"] or "").startswith("TOLD_")
    assert len(cd_muts[-1]["old_text"]) == 2048
    assert len(cd_muts[-1]["text"]) == 2048
    assert cd_muts[-1]["truncated"] is True


@pytest.mark.integration
def test_expanded_interactions_throttling_and_rich_fields(tmp_path):
    """DOM-03 & DOM-04: throttling, expanded events, modifiers, clipboard, contenteditable, files."""
    server, port = _start_server()
    cfg = _make_cfg(tmp_path)
    storage = StorageManager(cfg.output_dir, cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg)
    recorder.start_recording()
    ctrl_q: queue.Queue = queue.Queue(maxsize=64)
    bm = bm_mod.BrowserManager(
        recorder,
        ctrl_q,
        start_url=f"http://127.0.0.1:{port}/",
        browser_mode="isolated",
        cfg=cfg,
    )

    try:
        bm.start()
        assert _wait_ready(ctrl_q), "Browser did not reach READY state"
        time.sleep(1.5)

        _run_eval(
            bm,
            """(() => {
                const btn = document.getElementById('btn');
                const dz = document.getElementById('drag-zone');

                // Burst of 20 pointermove and 20 wheel events (should throttle at 100ms)
                for (let i = 0; i < 20; i++) {
                    dz.dispatchEvent(new PointerEvent('pointermove', {
                        bubbles: true, clientX: i, clientY: i * 2
                    }));
                    dz.dispatchEvent(new WheelEvent('wheel', {
                        bubbles: true, clientX: 10 + i, clientY: 20 + i, deltaY: 50
                    }));
                }

                // Discrete contextmenu
                btn.dispatchEvent(new MouseEvent('contextmenu', {
                    bubbles: true, clientX: 42, clientY: 84
                }));

                // Keyboard event with modifiers, code, and repeat
                const inp = document.getElementById('txt-input');
                inp.dispatchEvent(new KeyboardEvent('keydown', {
                    bubbles: true,
                    key: 'K',
                    code: 'KeyK',
                    ctrlKey: true,
                    shiftKey: true,
                    altKey: false,
                    metaKey: false,
                    repeat: true
                }));

                // contenteditable input value
                const ce = document.getElementById('ce');
                ce.innerText = 'EDITED_RICH_TEXT';
                ce.dispatchEvent(new Event('input', { bubbles: true }));

                // copy event falling back to window.getSelection()
                const range = document.createRange();
                range.selectNodeContents(document.getElementById('copy-src'));
                const sel = window.getSelection();
                sel.removeAllRanges();
                sel.addRange(range);
                document.getElementById('copy-src').dispatchEvent(
                    new Event('copy', { bubbles: true })
                );

                // paste event exceeding 64KB clipboard cap
                const dt = new DataTransfer();
                dt.setData('text/plain', 'C'.repeat(70000));
                inp.dispatchEvent(new ClipboardEvent('paste', {
                    bubbles: true,
                    clipboardData: dt
                }));

                // file input metadata via DataTransfer
                const fi = document.getElementById('file-input');
                const fdt = new DataTransfer();
                fdt.items.add(new File(['hello world'], 'sample.txt', {
                    type: 'text/plain',
                    lastModified: 1700000000000
                }));
                fi.files = fdt.files;
                fi.dispatchEvent(new Event('change', { bubbles: true }));

                // resize event (window target must not throw)
                window.dispatchEvent(new Event('resize'));
            })()""",
            wait_s=0.6,
        )

        result = finalize_capture_session(
            recorder, bm, storage, stop_browser=True, drain_timeout=5.0, join_timeout=15.0
        )
    finally:
        server.shutdown()
        server.server_close()

    assert result.ok is True, f"Finalize failed: {result.storage_errors}"

    rows = _read_jsonl(Path(storage.interaction_manifest_path))
    by_type = {}
    for row in rows:
        by_type.setdefault(row.get("event_type"), []).append(row)

    # Throttling: 20 rapid events collapse into leading + trailing (<< 20)
    pm = by_type.get("pointermove", [])
    assert 1 <= len(pm) <= 5, f"Expected throttled pointermove, got {len(pm)}"
    assert pm[-1]["coordinates"] == {"x": 19, "y": 38}, "Trailing pointermove lost"

    wh = by_type.get("wheel", [])
    assert 1 <= len(wh) <= 5, f"Expected throttled wheel, got {len(wh)}"
    assert wh[-1]["coordinates"] == {"x": 29, "y": 39}, "Trailing wheel lost"

    # Discrete contextmenu
    cm = by_type.get("contextmenu", [])
    assert cm and cm[0]["coordinates"] == {"x": 42, "y": 84}

    # Keyboard modifiers, code, repeat
    kd = [r for r in by_type.get("keydown", []) if r.get("key") == "K"]
    assert kd
    assert kd[0]["key_code"] == "KeyK"
    assert kd[0]["repeat"] is True
    assert kd[0]["modifiers"] == {"ctrl": True, "shift": True, "alt": False, "meta": False}

    # contenteditable target_value
    ce_ev = [r for r in by_type.get("input", []) if r.get("target_selector", "").endswith("#ce")]
    assert ce_ev
    assert ce_ev[0]["target_value"] == "EDITED_RICH_TEXT"
    assert ce_ev[0]["value_recorded"] is True

    # copy selection fallback
    cp = by_type.get("copy", [])
    assert cp and cp[0]["clipboard_data"] == "COPY_THIS_SECRET_TEXT"

    # paste capped at 64KB (65536)
    pa = by_type.get("paste", [])
    assert pa
    assert len(pa[0]["clipboard_data"]) == 65536
    assert pa[0]["clipboard_data"].startswith("CCC")

    # file input metadata
    ch = [r for r in by_type.get("change", []) if r.get("target_selector", "").endswith("#file-input")]
    assert ch
    assert ch[0]["files"] == [
        {
            "name": "sample.txt",
            "size": 11,
            "type": "text/plain",
            "last_modified": 1700000000000,
        }
    ]

    # window resize handled cleanly
    rz = by_type.get("resize", [])
    assert rz and rz[0]["target_tag"] == "window"
