import os
import re
import sys
import json
import time
import base64
import binascii
import datetime
import socket
import subprocess
import threading
import logging
from collections import deque
import queue
from typing import Dict, List, Optional
from network_recorder import NetworkRecorder
from persistence_worker import SubmitResult, WriteTask
from resource_classifier import _sanitize_extension, determine_extension, sanitize_filename_component
from config import AppConfig, config, chrome_user_data_dir, find_chrome_executable
from storage_probes import (
    CACHE_STORAGE_SNAPSHOT_JS,
    INDEXEDDB_HOOK_JS,
    INDEXEDDB_SNAPSHOT_JS,
    WEB_STORAGE_HOOK_JS,
    WEB_STORAGE_SNAPSHOT_JS,
)
from stream_probes import MESSAGING_HOOK_JS, WEBRTC_HOOK_JS
from timing_probes import ENV_METADATA_JS, TIMING_SNAPSHOT_JS, WEB_VITALS_OBSERVER_JS
from worker_cdp import WorkerCDPRouter

_MAX_SSE_DATA_LEN = 65536
_WORKER_TARGET_TYPES = ("worker", "service_worker", "shared_worker")
_MAX_TIMING_ENTRIES = 500
_VALID_SCREENSHOT_MODES = ("off", "navigation", "interaction", "interval")

_ALLOWED_IDB_MUTATION_FIELDS = (
    "operation",
    "origin",
    "database",
    "store",
    "key",
    "value",
    "truncated",
)
_MAX_IDB_MUTATION_JSON_BYTES = 256 * 1024
_IDB_MUTATION_ENVELOPE_HEADROOM = 512

_ALLOWED_TIMING_ENTRY_FIELDS = (
    "entryType",
    "name",
    "initiatorType",
    "startTime",
    "duration",
    "dns_ms",
    "tcp_ms",
    "tls_ms",
    "ttfb_ms",
    "download_ms",
    "total_ms",
    "transferSize",
    "encodedBodySize",
    "decodedBodySize",
    "nextHopProtocol",
    "dom_content_loaded_ms",
    "load_ms",
    "renderTime",
    "loadTime",
    "size",
    "id",
    "url",
    "element_tag",
    "value",
    "hadRecentInput",
    "lastInputTime",
    "detail",
)
_MAX_TIMING_ORIGIN_LEN = 2048
_MAX_TIMING_REASON_LEN = 64
_MAX_TIMING_ENTRY_JSON_BYTES = 16 * 1024
_MAX_TIMING_BATCH_JSON_BYTES = 512 * 1024


def _hashable_timing_scalar(val):
    return val if (val is None or isinstance(val, (str, int, float, bool))) else None


def _clamp_binding_str(val, max_len: int, default: str = "") -> str:
    if not isinstance(val, str):
        return default
    return val[:max_len] if val else default


def _json_utf8_len(obj) -> int:
    return len(json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8"))


def _sanitize_idb_mutation_payload(payload: dict) -> dict:
    clean = {k: payload[k] for k in _ALLOWED_IDB_MUTATION_FIELDS if k in payload}
    clean["truncated"] = bool(clean.get("truncated", False))
    limit = _MAX_IDB_MUTATION_JSON_BYTES - _IDB_MUTATION_ENVELOPE_HEADROOM
    if _json_utf8_len(clean) > limit:
        clean["value"] = None
        clean["truncated"] = True
        clean["truncation_reason"] = "max_mutation_payload_bytes"
        if _json_utf8_len(clean) > limit:
            clean["key"] = None
            for field, cap in (("operation", 64), ("origin", _MAX_TIMING_ORIGIN_LEN), ("database", 256), ("store", 256)):
                if field in clean:
                    clean[field] = _clamp_binding_str(clean[field], cap)
    return clean

try:
    from playwright_stealth import Stealth
except ImportError:
    Stealth = None

logger = logging.getLogger(__name__)

_MAX_CONSOLE_ARGS = 20
_MAX_CONSOLE_ARG_LEN = 4096
_MAX_CONSOLE_TEXT_LEN = 16384
_MAX_CONSOLE_STACK_LEN = 16384
_VALID_DIALOG_POLICIES = ("observe_cdp", "auto_safe", "accept", "dismiss")


def _truncate_str(value: str, max_len: int):
    s = "" if value is None else str(value)
    if len(s) > max_len:
        return s[:max_len], True
    return s, False


def _serialize_console_arg(arg, max_arg_len: int = _MAX_CONSOLE_ARG_LEN):
    """Safely serialize a Playwright JSHandle console argument with a byte/char cap."""
    try:
        val = arg.json_value()
    except Exception:
        val = str(arg)
    try:
        encoded = json.dumps(val, ensure_ascii=False, default=str)
    except Exception:
        encoded = str(val)
    if len(encoded) > max_arg_len:
        return encoded[:max_arg_len], True
    try:
        # Ensure pure JSON-serializable value (fallback to string if custom type slipped in)
        return json.loads(encoded), False
    except Exception:
        return encoded, False


def _read_devtools_active_port(user_data_dir: str):
    """Read and strictly validate (port, ws_path) from Chrome's DevToolsActivePort."""
    if not user_data_dir:
        return None
    dap_path = os.path.join(user_data_dir, "DevToolsActivePort")
    if not os.path.isfile(dap_path):
        return None
    try:
        with open(dap_path, "r", encoding="utf-8") as fh:
            raw = fh.read()
        if any((ord(ch) < 0x20 and ch not in ("\r", "\n")) or ord(ch) == 0x7f for ch in raw):
            return None
        lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        if not lines:
            return None
        port_str = lines[0]
        if not re.fullmatch(r"[0-9]+", port_str):
            return None
        port = int(port_str)
        if not (1 <= port <= 65535):
            return None
        if len(lines) > 1:
            ws_path = lines[1]
            if not ws_path.startswith("/devtools/"):
                return None
            if any(ch.isspace() for ch in ws_path):
                return None
            if any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in ws_path):
                return None
            if any(ch in ws_path for ch in ("\\", "?", "#")):
                return None
            if ".." in ws_path.split("/"):
                return None
        else:
            ws_path = "/devtools/browser"
        return port, ws_path
    except Exception:
        return None


def _is_devtools_port_reachable(user_data_dir: str) -> bool:
    info = _read_devtools_active_port(user_data_dir)
    if not info:
        return False
    port, _ = info
    try:
        with socket.create_connection(("localhost", port), timeout=0.5):
            return True
    except OSError:
        return False


def _is_browser_process_running(channel: str = "chrome") -> bool:
    if sys.platform == "win32":
        exe_name = "msedge.exe" if channel == "msedge" else "chrome.exe"
        try:
            res = subprocess.run(
                ["tasklist", "/FI", f"IMAGENAME eq {exe_name}", "/NH"],
                capture_output=True,
                text=True,
                timeout=3,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return exe_name.lower() in res.stdout.lower()
        except Exception:
            return False
    return False


def _cookie_matches_hosts(cookie_domain: str, hosts: set) -> bool:
    dom = (cookie_domain or "").lstrip(".").lower()
    if not dom:
        return False
    for host in hosts:
        h = host.lower()
        if h == dom or h.endswith("." + dom):
            return True
    return False


# Idempotent WeakMap tracker for newly attached closed shadow roots.
# Installed whenever enable_dom_snapshots is True (even if enable_interactions is False),
# without mutating the live DOM or altering attachShadow's return value.
# Pre-existing closed shadow roots created before init script injection remain unavailable.
SHADOW_TRACKER_JS = """(() => {
    if (window.__recorder_shadowTrackerInstalled) return;
    try {
        Object.defineProperty(window, '__recorder_shadowTrackerInstalled', {
            value: true,
            writable: false,
            configurable: false,
            enumerable: false
        });
    } catch (e) {
        return;
    }

    const closedRoots = new WeakMap();
    const origAttachShadow = Element.prototype.attachShadow;
    if (typeof origAttachShadow === 'function') {
        Element.prototype.attachShadow = function(init) {
            const shadowRoot = origAttachShadow.call(this, init);
            if (init && init.mode === 'closed') {
                closedRoots.set(this, shadowRoot);
            }
            if (typeof window.__recorder_observeShadowRoot === 'function') {
                try { window.__recorder_observeShadowRoot(shadowRoot); } catch (e) {}
            }
            return shadowRoot;
        };
    }

    try {
        Object.defineProperty(window, '__recorder_getShadowRoot', {
            value: function(node) {
                if (!node) return null;
                return node.shadowRoot || closedRoots.get(node) || null;
            },
            writable: false,
            configurable: false,
            enumerable: false
        });
    } catch (e) {}
})();
"""


# Idempotent SPA route-change (200 ms debounced) and unload DOM snapshot trigger.
# Shares window.__recorder_historyHooks with the mutation/interaction script so
# history.pushState/replaceState are wrapped at most once and mutations flush first.
SPA_DOM_SNAPSHOT_JS = """(() => {
    if (window.__recorder_spaSnapshotInstalled) return;
    try {
        Object.defineProperty(window, '__recorder_spaSnapshotInstalled', {
            value: true,
            writable: false,
            configurable: false,
            enumerable: false
        });
    } catch (e) {
        return;
    }

    const SPA_DEBOUNCE_MS = 200;
    let spaTimer = null;

    function ensureHistoryHooks() {
        let hooks = window.__recorder_historyHooks;
        if (!hooks) {
            hooks = { before: [], after: [], installed: false };
            try {
                Object.defineProperty(window, '__recorder_historyHooks', {
                    value: hooks,
                    configurable: true,
                    enumerable: false
                });
            } catch (e) {
                window.__recorder_historyHooks = hooks;
            }
        }
        if (!hooks.installed && window.history) {
            hooks.installed = true;
            for (const methodName of ['pushState', 'replaceState']) {
                const orig = window.history[methodName];
                if (typeof orig !== 'function') continue;
                window.history[methodName] = function(...args) {
                    for (const fn of hooks.before) {
                        try { fn(methodName); } catch (e) {}
                    }
                    const res = orig.apply(this, args);
                    for (const fn of hooks.after) {
                        try { fn(methodName); } catch (e) {}
                    }
                    return res;
                };
            }
        }
        return hooks;
    }

    function sendTrigger(reason) {
        if (typeof window.notify_dom_snapshot === 'function') {
            try {
                window.notify_dom_snapshot({
                    reason: reason,
                    url: String(window.location ? window.location.href : '')
                }).catch(() => {});
            } catch (e) {}
        }
    }

    function scheduleSpaSnapshot() {
        if (spaTimer !== null) {
            clearTimeout(spaTimer);
        }
        spaTimer = setTimeout(() => {
            spaTimer = null;
            sendTrigger('spa_navigation');
        }, SPA_DEBOUNCE_MS);
    }

    function sendUnloadSnapshot(ev) {
        if (spaTimer !== null) {
            clearTimeout(spaTimer);
            spaTimer = null;
        }
        sendTrigger((ev && ev.type) ? ev.type : 'unload');
    }

    ensureHistoryHooks().after.push(scheduleSpaSnapshot);
    window.addEventListener('popstate', scheduleSpaSnapshot, { capture: true, passive: true });
    window.addEventListener('hashchange', scheduleSpaSnapshot, { capture: true, passive: true });
    window.addEventListener('beforeunload', sendUnloadSnapshot, { capture: true, passive: true });
    window.addEventListener('pagehide', sendUnloadSnapshot, { capture: true, passive: true });
})();
"""


# Shared DOM serializer injected via add_init_script (gated on enable_dom_snapshots)
# and reused inline as a fallback in capture_frame_dom() for pre-existing tabs.
# Captures OPEN shadow roots and newly attached CLOSED shadow roots tracked by
# SHADOW_TRACKER_JS (as <template shadowrootmode="open|closed">).
# Pre-existing closed shadow roots created before init script injection remain unavailable.
DOM_SERIALIZER_JS = """(() => {
    const VOID_ELEMENTS = new Set([
        'area', 'base', 'br', 'col', 'embed', 'hr', 'img',
        'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'
    ]);
    const RAW_TEXT_ELEMENTS = new Set([
        'script', 'style', 'xmp', 'iframe', 'noembed',
        'noframes', 'noscript', 'plaintext'
    ]);
    const MAX_CSSOM_SHEET_BYTES = 512 * 1024;
    const MAX_CSSOM_TOTAL_BYTES = 2 * 1024 * 1024;
    const MAX_CSSOM_INLINE_BYTES = Math.floor(MAX_CSSOM_TOTAL_BYTES / 2);

    function escapeText(s) {
        return String(s)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;');
    }

    function escapeAttr(s) {
        return String(s)
            .replace(/&/g, '&amp;')
            .replace(/"/g, '&quot;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;');
    }

    function escapeComment(s) {
        let out = escapeAttr(String(s)).replace(/[\\r\\n]+/g, ' ');
        while (out.indexOf('--') !== -1) {
            out = out.replace(/--/g, '- -');
        }
        out = out.replace(/-+$/, '');
        return out;
    }

    function escapeStyleText(css) {
        return String(css).replace(/<\\/style/gi, '<\\\\/style');
    }

    function styleSheetMatchesStatic(sheetObj, staticText) {
        if (typeof CSSStyleSheet !== 'function') return null;
        if (/@import\\b/i.test(staticText)) return null;
        let liveRules;
        try {
            liveRules = sheetObj.cssRules;
        } catch (e) {
            return null;
        }
        if (!liveRules) return null;
        try {
            const baseline = new CSSStyleSheet();
            if (typeof baseline.replaceSync !== 'function') return null;
            baseline.replaceSync(staticText);
            const baseRules = baseline.cssRules;
            if (!baseRules) return null;
            if (liveRules.length !== baseRules.length) return false;
            for (let i = 0; i < liveRules.length; i++) {
                if (liveRules[i].cssText !== baseRules[i].cssText) return false;
            }
            return true;
        } catch (e) {
            return null;
        }
    }

    function serializeSheetRules(sheet, state, isInline) {
        if (!sheet) return { css: '', inaccessible: false, truncated: false };
        const effRemaining = state
            ? (isInline ? Math.min(state.remaining, state.inlineRemaining) : state.remaining)
            : MAX_CSSOM_TOTAL_BYTES;
        if (state && effRemaining <= 0) {
            state.truncated = true;
            return { css: '', inaccessible: false, truncated: true };
        }
        let rules;
        try {
            rules = sheet.cssRules;
        } catch (e) {
            return { css: null, inaccessible: true, truncated: false };
        }
        if (!rules || rules.length === 0) {
            return { css: '', inaccessible: false, truncated: false };
        }
        const limit = Math.min(MAX_CSSOM_SHEET_BYTES, effRemaining);
        let out = '';
        let truncated = false;
        for (let i = 0; i < rules.length; i++) {
            let text = '';
            try {
                text = rules[i].cssText + '\\n';
            } catch (e) {
                continue;
            }
            if (out.length + text.length > limit) {
                truncated = true;
                if (state) {
                    state.truncated = true;
                    if (isInline) {
                        state.inlineRemaining = (limit === state.inlineRemaining) ? 0 : Math.max(0, state.inlineRemaining - out.length);
                    }
                    state.remaining = (limit === state.remaining) ? 0 : Math.max(0, state.remaining - out.length);
                }
                break;
            }
            out += text;
        }
        if (!truncated && state) {
            state.remaining = Math.max(0, state.remaining - out.length);
            if (isInline) {
                state.inlineRemaining = Math.max(0, state.inlineRemaining - out.length);
            }
        }
        return { css: escapeStyleText(out), inaccessible: false, truncated: truncated };
    }

    function serializeAdoptedSheets(sheets, state) {
        if (!sheets || !sheets.length) return '';
        let html = '';
        for (let i = 0; i < sheets.length; i++) {
            if (state && state.remaining <= 0) {
                state.truncated = true;
                html += '<!-- recorder:cssom-truncated -->';
                break;
            }
            const res = serializeSheetRules(sheets[i], state, false);
            if (res.inaccessible) {
                html += '<!-- recorder:cssom-inaccessible -->';
                continue;
            }
            if (res.css) {
                html += '<style data-recorder-adopted="true">' + res.css + '</style>';
            }
            if (res.truncated) {
                html += '<!-- recorder:cssom-truncated -->';
            }
        }
        return html;
    }

    function serializeDoctype() {
        const dt = document.doctype;
        if (!dt || !dt.name) return '';
        let out = '<!DOCTYPE ' + dt.name;
        if (dt.publicId) {
            out += ' PUBLIC "' + dt.publicId + '"';
            if (dt.systemId) out += ' "' + dt.systemId + '"';
        } else if (dt.systemId) {
            out += ' SYSTEM "' + dt.systemId + '"';
        }
        return out + '>';
    }

    function serializeNode(node, inRawText, state) {
        if (!node) return '';
        if (node.nodeType === Node.TEXT_NODE) {
            const val = node.nodeValue === null ? '' : String(node.nodeValue);
            return inRawText ? val : escapeText(val);
        }
        if (node.nodeType === Node.COMMENT_NODE) {
            return '<!--' + (node.nodeValue === null ? '' : String(node.nodeValue)) + '-->';
        }
        if (node.nodeType !== Node.ELEMENT_NODE) return '';

        const tag = node.tagName.toLowerCase();
        const isInput = tag === 'input';
        const isOption = tag === 'option';
        const inputType = isInput ? String(node.type || '').toLowerCase() : '';
        const isCheckable = isInput && (inputType === 'checkbox' || inputType === 'radio');

        let html = '<' + tag;
        if (node.attributes) {
            for (const attr of node.attributes) {
                const attrLower = attr.name.toLowerCase();
                if (isCheckable && attrLower === 'checked') continue;
                if (isInput && !isCheckable && attrLower === 'value') continue;
                if (isOption && attrLower === 'selected') continue;
                html += ' ' + attr.name + '="' + escapeAttr(String(attr.value)) + '"';
            }
        }
        // Emit live form state without mutating the live DOM (unredacted per data policy,
        // including input[type="password"]).
        if (isCheckable) {
            if (node.checked) html += ' checked';
        } else if (isInput) {
            html += ' value="' + escapeAttr(String(node.value)) + '"';
        } else if (isOption) {
            if (node.selected) html += ' selected';
        }
        html += '>';

        if (VOID_ELEMENTS.has(tag)) {
            if (tag === 'link') {
                const rel = String(node.getAttribute ? (node.getAttribute('rel') || '') : '').toLowerCase();
                if (rel.split(/\\s+/).includes('stylesheet')) {
                    let sheetObj = null;
                    try { sheetObj = node.sheet; } catch (e) {}
                    if (sheetObj) {
                        try {
                            void sheetObj.cssRules;
                        } catch (e) {
                            const href = String(node.getAttribute('href') || '');
                            html += '<!-- recorder:cssom-inaccessible href="' + escapeComment(href) + '" -->';
                        }
                    }
                }
            }
            return html;
        }

        if (tag === 'style') {
            let staticText = '';
            for (const child of node.childNodes) {
                staticText += serializeNode(child, true, state);
            }
            let sheetObj = null;
            try { sheetObj = node.sheet; } catch (e) {}
            if (!staticText.trim()) {
                if (sheetObj) {
                    const prevRemaining = state ? state.remaining : 0;
                    const prevInline = state ? state.inlineRemaining : 0;
                    const res = serializeSheetRules(sheetObj, state, true);
                    if (!res.inaccessible && (res.css || res.truncated)) {
                        if (res.css) {
                            html = html.slice(0, -1) + ' data-recorder-cssom="true">' + res.css + '</style>';
                        } else {
                            html += '</style>';
                        }
                        if (res.truncated) {
                            html += '<!-- recorder:cssom-truncated -->';
                        }
                        return html;
                    }
                    if (state && res.inaccessible) {
                        state.remaining = prevRemaining;
                        state.inlineRemaining = prevInline;
                    }
                }
                html += staticText + '</style>';
                return html;
            }
            html += staticText + '</style>';
            if (sheetObj) {
                const matchesStatic = styleSheetMatchesStatic(sheetObj, staticText);
                if (matchesStatic === true) {
                    return html;
                }
                const prevRemaining = state ? state.remaining : 0;
                const prevInline = state ? state.inlineRemaining : 0;
                const res = serializeSheetRules(sheetObj, state, true);
                if (!res.inaccessible) {
                    if (matchesStatic === false) {
                        if (res.css) {
                            html += '<style data-recorder-cssom="true">' + res.css + '</style>';
                        }
                        if (res.truncated) {
                            html += '<!-- recorder:cssom-truncated -->';
                        }
                    } else {
                        const normStatic = staticText.replace(/\\s+/g, '');
                        const normLive = res.css ? res.css.replace(/\\s+/g, '') : '';
                        if (res.css && normLive !== normStatic) {
                            html += '<style data-recorder-cssom="true">' + res.css + '</style>';
                            if (res.truncated) {
                                html += '<!-- recorder:cssom-truncated -->';
                            }
                        } else if (res.truncated) {
                            html += '<!-- recorder:cssom-truncated -->';
                        } else if (state) {
                            state.remaining = prevRemaining;
                            state.inlineRemaining = prevInline;
                        }
                    }
                }
            }
            return html;
        }

        if (tag === 'html' && !document.head && state && !state.headAdoptedEmitted) {
            state.headAdoptedEmitted = true;
            try {
                html += serializeAdoptedSheets(document.adoptedStyleSheets, state);
            } catch (e) {}
        }

        // Open shadow roots and newly attached closed shadow roots tracked via WeakMap.
        const sr = node.shadowRoot || (window.__recorder_getShadowRoot ? window.__recorder_getShadowRoot(node) : null);
        if (sr) {
            const mode = node.shadowRoot ? 'open' : 'closed';
            html += '<template shadowrootmode="' + mode + '">';
            for (const child of sr.childNodes) {
                html += serializeNode(child, false, state);
            }
            try {
                html += serializeAdoptedSheets(sr.adoptedStyleSheets, state);
            } catch (e) {}
            html += '</template>';
        }

        if (tag === 'template' && node.content) {
            for (const child of node.content.childNodes) {
                html += serializeNode(child, false, state);
            }
        } else if (tag === 'textarea') {
            html += escapeText(String(node.value));
        } else {
            const childInRawText = RAW_TEXT_ELEMENTS.has(tag);
            for (const child of node.childNodes) {
                html += serializeNode(child, childInRawText, state);
            }
        }

        if (tag === 'head' && state && !state.headAdoptedEmitted) {
            state.headAdoptedEmitted = true;
            try {
                html += serializeAdoptedSheets(document.adoptedStyleSheets, state);
            } catch (e) {}
        }

        html += '</' + tag + '>';
        return html;
    }

    function serializeDOM() {
        if (!document.documentElement) return '';
        const state = {
            remaining: MAX_CSSOM_TOTAL_BYTES,
            inlineRemaining: MAX_CSSOM_INLINE_BYTES,
            truncated: false,
            headAdoptedEmitted: false
        };
        return serializeDoctype() + serializeNode(document.documentElement, false, state);
    }

    try {
        Object.defineProperty(window, '__recorder_serializeDOM', {
            value: serializeDOM,
            writable: false,
            configurable: false
        });
    } catch (_) {
        // Page already defined a non-configurable property; capture_frame_dom()
        // invokes DOM_SERIALIZER_JS directly so global tampering is ineffective.
    }

    return serializeDOM();
})();
"""


_TERMINAL_CONTROL_STATES = (
    "ERROR",
    "CLOSED",
    "RECORDING_STOPPED",
    "NEW_SESSION_READY",
)


class BrowserManager(threading.Thread):
    def __init__(self, recorder: NetworkRecorder, gui_msg_queue: queue.Queue, start_url: str = None, browser_mode: str = None, cfg: Optional[AppConfig] = None):
        super().__init__()
        self.recorder = recorder
        self.gui_msg_queue = gui_msg_queue
        self.control_queue = gui_msg_queue
        self.cfg = cfg if cfg is not None else config
        self.playwright = None
        self.browser = None
        self.context = None
        self.running = True
        self.daemon = True
        self.page_counter = 0
        self.cdp_sessions = {}
        self.start_url = start_url
        self.browser_mode = browser_mode or getattr(self.cfg, "browser_mode", "isolated")
        self._cdp_attached = False
        self._browser_cdp_session = None
        self._cdp_download_capture_active: bool = False
        self._cdp_download_staging_dir: Optional[str] = None
        self._cdp_download_storage_ref = None
        self._cdp_download_worker_ref = None
        self._cdp_downloads_inflight: Dict[str, dict] = {}
        self._cdp_downloads_lock = threading.Lock()
        self._cdp_download_listeners_attached: bool = False
        self._pure_cdp = None
        self._opened_own_page = None
        self.command_queue: queue.Queue = queue.Queue(maxsize=8192)
        self._priority_commands: queue.Queue = queue.Queue(maxsize=32)
        self._cmd_stats_lock = threading.Lock()
        self._control_lock = threading.Lock()
        self.dropped_commands: int = 0
        self.dropped_critical_commands: int = 0
        self._pending_terminal_state: Optional[dict] = None
        self._pending_terminal_states: deque = deque()
        self.nav_counter = 0
        self.frame_urls = {} # frame_id -> url
        self.latest_nav_id = {}
        self.latest_dom_id = {}
        self._page_frame_ids: Dict[str, set] = {}
        self._page_openers: Dict[str, Optional[str]] = {}
        self._active_downloads: Dict[str, set] = {}
        self._pending_dialogs: Dict[str, dict] = {}
        self._console_counter = 0
        self._dialog_counter = 0
        self._storage_event_counter = 0
        self._cache_storage_counter = 0
        self._cache_storage_bytes_written = 0
        self._cache_storage_storage_ref = None
        self._idb_counter = 0
        self._idb_bytes_written = 0
        self._idb_storage_ref = None
        self._idb_mutation_counter = 0
        self._idb_mutation_truncated_logged = False
        self._last_cookie_state: Dict[tuple, dict] = {}
        self._cookie_storage_ref = None
        self._cookie_event_counter = 0
        self._sse_counter = 0
        self._worker_counter = 0
        self._messaging_counter = 0
        self._webrtc_counter = 0
        self._cdp_req_sequences: Dict[str, int] = {}
        self._attached_worker_sessions: set = set()
        self._worker_storage_ref = None
        self._worker_cdp = WorkerCDPRouter(
            emit_event=self._emit_worker_event,
            get_browser=lambda: self.browser or getattr(self.context, "browser", None),
            browser_mode=self.browser_mode,
            enabled=(
                bool(getattr(self.cfg, "enable_worker_capture", True))
                and self.browser_mode != "main_chrome_cdp"
            ),
            can_emit=lambda: self.recorder.can_admit_new(),
            on_degrade=self._on_worker_cdp_degraded,
        )
        self._ss_counter = 0
        self._ss_bytes_written = 0
        self._ss_truncated_logged = False
        self._ss_storage_ref = None
        self._last_interaction_ss_mono = 0.0
        self._screencast_counter = 0
        self._screencast_bytes_written = 0
        self._screencast_truncated_logged = False
        self._screencast_capped = False
        self._screencast_storage_ref = None
        self._screencast_active_pages: set = set()
        self._screencast_lock = threading.Lock()
        self._seen_timing_keys: Dict[str, set] = {}
        self._timing_counter = 0
        self._env_captured = False
        self._env_storage_ref = None
        self.interaction_counter = 0
        self.primary_page = None
        self.pages_by_id = {}

    def get_stream_counters(self) -> Dict[str, int]:
        """Return a lock-free snapshot of live v2.0 stream counters for UI display."""
        return {
            "console": int(self._console_counter),
            "dialogs": int(self._dialog_counter),
            "web_storage": int(self._storage_event_counter),
            "indexeddb": int(self._idb_counter),
            "cache_storage": int(self._cache_storage_counter),
            "cookies": int(self._cookie_event_counter),
            "sse": int(self._sse_counter),
            "workers": int(self._worker_counter),
            "messaging": int(self._messaging_counter),
            "webrtc": int(self._webrtc_counter),
            "screenshots": int(self._ss_counter),
            "timing": int(self._timing_counter),
        }

    def take_command_metrics(self) -> Dict[str, int]:
        """Atomically snapshot and reset dropped command counters for session metrics."""
        with self._cmd_stats_lock:
            metrics = {
                "dropped_commands": self.dropped_commands,
                "dropped_critical_commands": self.dropped_critical_commands,
            }
            self.dropped_commands = 0
            self.dropped_critical_commands = 0
        return metrics

    def drain_pending_terminal_states(self) -> List[dict]:
        """Return and clear terminal state messages latched when control_queue was full."""
        with self._cmd_stats_lock:
            items = list(self._pending_terminal_states)
            self._pending_terminal_states.clear()
            self._pending_terminal_state = None
        return items

    def _put_control(self, msg: dict) -> bool:
        """Non-blocking emit onto bounded control_queue; preserves terminal states."""
        q = self.control_queue
        if q is None:
            return False
        try:
            q.put_nowait(msg)
            return True
        except queue.Full:
            is_terminal = (
                isinstance(msg, dict)
                and msg.get("state") in _TERMINAL_CONTROL_STATES
            )
            if is_terminal:
                with self._control_lock:
                    existing = []
                    while True:
                        try:
                            existing.append(q.get_nowait())
                        except queue.Empty:
                            break
                    # Drop the oldest non-terminal item while keeping FIFO order of everything else.
                    dropped_idx = next(
                        (
                            i
                            for i, item in enumerate(existing)
                            if isinstance(item, dict)
                            and item.get("state") not in _TERMINAL_CONTROL_STATES
                        ),
                        None,
                    )
                    if dropped_idx is not None:
                        del existing[dropped_idx]
                    overflow_terminals = []
                    for item in existing:
                        try:
                            q.put_nowait(item)
                        except queue.Full:
                            if (
                                isinstance(item, dict)
                                and item.get("state") in _TERMINAL_CONTROL_STATES
                            ):
                                overflow_terminals.append(item)
                    sent = False
                    try:
                        q.put_nowait(msg)
                        sent = True
                    except queue.Full:
                        overflow_terminals.append(msg)
                    if overflow_terminals:
                        with self._cmd_stats_lock:
                            self._pending_terminal_states.extend(overflow_terminals)
                            self._pending_terminal_state = overflow_terminals[-1]
                        logger.warning(
                            "control_queue full; latched %d terminal state(s) (latest=%s)",
                            len(overflow_terminals),
                            overflow_terminals[-1].get("state"),
                        )
                    return sent
            logger.warning(
                "control_queue full; dropping non-terminal message %s",
                msg.get("state") if isinstance(msg, dict) else type(msg).__name__,
            )
            return False

    def _enqueue_command(
        self,
        cmd: dict,
        *,
        critical: bool = False,
        timeout: float = 0.0,
    ) -> bool:
        """Enqueue onto bounded command_queue without ever blocking the Playwright thread."""
        on_pw_thread = threading.current_thread() is self
        try:
            if on_pw_thread or timeout <= 0:
                self.command_queue.put_nowait(cmd)
            else:
                self.command_queue.put(cmd, timeout=timeout)
            return True
        except queue.Full:
            with self._cmd_stats_lock:
                if critical:
                    self.dropped_critical_commands += 1
                    count = self.dropped_critical_commands
                else:
                    self.dropped_commands += 1
                    count = self.dropped_commands
            if count == 1 or count % 500 == 0:
                logger.warning(
                    "command_queue full; dropped %s command action=%s (total=%d)",
                    "critical" if critical else "non-critical",
                    cmd.get("action"),
                    count,
                )
            return False

    def _sync_storage_session_refs(self, storage) -> None:
        with self.recorder.lock:
            if storage is not self._cookie_storage_ref:
                if self._cookie_storage_ref is not None:
                    self._last_cookie_state = {}
                self._cookie_storage_ref = storage
            if storage is not self._idb_storage_ref:
                if self._idb_storage_ref is not None:
                    self._idb_bytes_written = 0
                    self._idb_mutation_counter = 0
                    self._idb_mutation_truncated_logged = False
                self._idb_storage_ref = storage
            if storage is not self._cache_storage_storage_ref:
                if self._cache_storage_storage_ref is not None:
                    self._cache_storage_bytes_written = 0
                self._cache_storage_storage_ref = storage
            if storage is not self._ss_storage_ref:
                if self._ss_storage_ref is not None:
                    self._ss_counter = 0
                    self._ss_bytes_written = 0
                    self._ss_truncated_logged = False
                self._ss_storage_ref = storage
            if storage is not self._screencast_storage_ref:
                with self._screencast_lock:
                    if self._screencast_storage_ref is not None:
                        self._screencast_counter = 0
                        self._screencast_bytes_written = 0
                        self._screencast_truncated_logged = False
                        self._screencast_capped = False
                        self._screencast_active_pages.clear()
                    self._screencast_storage_ref = storage
            if storage is not self._env_storage_ref:
                if self._env_storage_ref is not None:
                    self._env_captured = False
                    self._seen_timing_keys.clear()
                self._env_storage_ref = storage

    def _poll_live_cookies(self, pre_fetched: Optional[list] = None) -> None:
        """Diff context cookies against previous snapshot and emit added/updated/deleted rows."""
        if not self.context:
            return
        if not getattr(self.cfg, "save_cookies", True) or not getattr(self.cfg, "enable_live_cookies", True):
            return
        if not self.recorder.can_admit_new():
            return
        storage = getattr(self.recorder, "storage", None)
        if storage is None:
            return
        self._sync_storage_session_refs(storage)

        try:
            if pre_fetched is not None:
                cookies = pre_fetched
            elif self._cdp_attached:
                with self.recorder.lock:
                    recorded_hosts = set(getattr(self.recorder, "recorded_hosts", set()))
                if not recorded_hosts:
                    return
                all_cookies = self.context.cookies()
                cookies = [
                    c for c in all_cookies
                    if _cookie_matches_hosts(c.get("domain", ""), recorded_hosts)
                ]
            else:
                cookies = self.context.cookies()
        except Exception as exc:
            logger.debug("live cookie poll failed: %s", exc)
            return

        current_state: Dict[tuple, dict] = {}
        for c in cookies:
            if not isinstance(c, dict):
                continue
            key = (
                str(c.get("name", "")),
                str(c.get("domain", "")),
                str(c.get("path", "/")),
            )
            current_state[key] = c

        import datetime
        prev_state = self._last_cookie_state
        now_iso = datetime.datetime.now().isoformat()

        for key, cookie in current_state.items():
            if key not in prev_state:
                change = "added"
            elif prev_state[key] != cookie:
                change = "updated"
            else:
                continue
            with self.recorder.lock:
                self._cookie_event_counter += 1
                cid = f"ck-{self._cookie_event_counter:06d}"
            self._submit_stream_event(
                "cookies",
                "cookies.jsonl",
                {
                    "event_id": cid,
                    "timestamp": now_iso,
                    "change": change,
                    "cookie": cookie,
                },
                required=False,
            )

        for key, old_cookie in prev_state.items():
            if key not in current_state:
                with self.recorder.lock:
                    self._cookie_event_counter += 1
                    cid = f"ck-{self._cookie_event_counter:06d}"
                self._submit_stream_event(
                    "cookies",
                    "cookies.jsonl",
                    {
                        "event_id": cid,
                        "timestamp": now_iso,
                        "change": "deleted",
                        "cookie": old_cookie,
                    },
                    required=False,
                )

        self._last_cookie_state = current_state

    def _collect_cookies_now(self) -> None:
        """Collect context cookies strictly on the Playwright thread."""
        if not self.context or not getattr(self.cfg, "save_cookies", True):
            return
        storage = getattr(self.recorder, "storage", None)
        if storage is None:
            return
        self._sync_storage_session_refs(storage)
        if self._cdp_attached:
            with self.recorder.lock:
                recorded_hosts = set(getattr(self.recorder, "recorded_hosts", set()))
            if recorded_hosts:
                all_cookies = self.context.cookies()
                filtered_cookies = [
                    c for c in all_cookies
                    if _cookie_matches_hosts(c.get("domain", ""), recorded_hosts)
                ]
                with storage.lock:
                    storage.final_cookies = filtered_cookies
                self._poll_live_cookies(pre_fetched=filtered_cookies)
        else:
            cookies = self.context.cookies()
            with storage.lock:
                storage.final_cookies = cookies
            self._poll_live_cookies(pre_fetched=cookies)

    def _collect_final_state_now(self) -> None:
        """Capture final storage, timing, and cookie diffs on the Playwright thread while RECORDING."""
        if not self.context or not self.recorder.can_admit_new():
            return
        for page in list(self.context.pages):
            try:
                if page is None or (callable(getattr(page, "is_closed", None)) and page.is_closed()):
                    continue
                page_id = getattr(page, "_page_id", "unknown")
                self._collect_page_storage_now(page, page_id, "stop")
                self._capture_timing_snapshot(page, page_id, "stop")
            except Exception as exc:
                logger.debug("final state snapshot failed for page: %s", exc)
        self._collect_cookies_now()
        self._worker_cdp.detach_all(emit_events=True)
        self._disable_cdp_downloads()

    def snapshot_final_state(self, timeout: float = 3.0) -> bool:
        """Request bounded final Stop-time snapshots on the Playwright thread before begin_drain()."""
        if self._pure_cdp is not None or self.browser_mode == "main_chrome_cdp":
            return False
        if not self.is_alive() or not self.recorder.can_admit_new():
            return False
        if threading.current_thread() is self:
            try:
                self._collect_final_state_now()
                return True
            except Exception as exc:
                logger.warning("snapshot_final_state failed on Playwright thread: %s", exc)
                return False
        done = threading.Event()
        result: dict = {}
        try:
            self._priority_commands.put(
                {"action": "snapshot_final_state", "event": done, "result": result},
                timeout=timeout,
            )
        except queue.Full:
            logger.warning("Could not enqueue snapshot_final_state: priority queue full")
            return False
        finished = done.wait(timeout=timeout)
        if not finished:
            logger.warning("Timed out waiting for snapshot_final_state on Playwright thread")
            return False
        if result.get("error"):
            logger.warning("snapshot_final_state failed: %s", result["error"])
            return False
        return True

    def snapshot_cookies(self, timeout: float = 3.0) -> bool:
        """Request a cookie snapshot (via PureCDP Storage.getCookies or Playwright thread)."""
        pure_cdp = self._pure_cdp
        if pure_cdp is not None:
            try:
                return pure_cdp.snapshot_cookies(timeout=timeout)
            except Exception as exc:
                logger.warning("snapshot_cookies failed in pure CDP mode: %s", exc)
                return False
        if not self.is_alive():
            return False
        if threading.current_thread() is self:
            try:
                self._collect_cookies_now()
                return True
            except Exception as exc:
                logger.warning("snapshot_cookies failed on Playwright thread: %s", exc)
                return False
        done = threading.Event()
        result: dict = {}
        try:
            self._priority_commands.put(
                {"action": "snapshot_cookies", "event": done, "result": result},
                timeout=timeout,
            )
        except queue.Full:
            logger.warning("Could not enqueue snapshot_cookies: priority queue full")
            return False
        finished = done.wait(timeout=timeout)
        if not finished:
            logger.warning("Timed out waiting for snapshot_cookies on Playwright thread")
            return False
        if result.get("error"):
            logger.warning("snapshot_cookies failed: %s", result["error"])
            return False
        return True

    def _launch_main_chrome_if_needed(self, channel: str):
        if _is_browser_process_running(channel):
            return
        exe = find_chrome_executable(channel)
        if not exe:
            raise RuntimeError(
                f"Could not find Chrome executable for channel '{channel}'. "
                "Please open Chrome manually or set BROWSER_RECORDER_CHROME_EXE."
            )
        kwargs = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            kwargs["start_new_session"] = True
        subprocess.Popen([exe], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs)

    def _wait_for_chrome_debug_endpoint(self) -> Optional[str]:
        """Launch/wait for Chrome remote debugging and return validated CDP ws URL."""
        channel = getattr(self.cfg, "chrome_channel", "chrome") or "chrome"
        custom_ud = os.environ.get("BROWSER_RECORDER_CHROME_USER_DATA_DIR", "").strip()
        chrome_ud = custom_ud or chrome_user_data_dir(channel)

        if not _is_devtools_port_reachable(chrome_ud):
            if not custom_ud:
                self._launch_main_chrome_if_needed(channel)
            self._put_control({
                "type": "STATE",
                "state": "WAITING_FOR_CHROME_DEBUG",
                "url": "chrome://inspect/#remote-debugging",
                "user_data_dir": chrome_ud,
            })
            wait_seconds = float(os.environ.get("BROWSER_RECORDER_DEBUG_WAIT_SECONDS", "120"))
            deadline = time.time() + wait_seconds
            while self.running and time.time() < deadline:
                if _is_devtools_port_reachable(chrome_ud):
                    break
                time.sleep(0.5)
            if not self.running:
                return None
            if not _is_devtools_port_reachable(chrome_ud):
                raise RuntimeError(
                    "Timed out waiting for Chrome remote debugging. "
                    "Open chrome://inspect/#remote-debugging in Chrome and check "
                    "'Allow remote debugging for this browser instance'."
                )

        self._put_control({"type": "STATE", "state": "CONNECTING_CHROME"})
        info = _read_devtools_active_port(chrome_ud)
        if not info:
            raise RuntimeError(f"DevToolsActivePort missing in {chrome_ud}")
        return f"ws://localhost:{info[0]}{info[1]}"

    def _run_pure_cdp(self) -> None:
        """Attach to Chrome directly via CDP WebSocket without sending Runtime.enable."""
        from pure_cdp_client import PureCDPClient

        try:
            endpoint = self._wait_for_chrome_debug_endpoint()
            if not endpoint or not self.running:
                return
            self._cdp_attached = True
            storage = getattr(self.recorder, "storage", None)
            if storage is not None:
                self.apply_capabilities(storage)
            client = PureCDPClient(
                endpoint,
                self.recorder,
                self.cfg,
                start_url=self.start_url,
                on_ready=lambda: self._put_control({"type": "STATE", "state": "READY"}),
            )
            self._pure_cdp = client
            if not self.running:
                client.stop()
                return
            client.run()
        except Exception as e:
            logger.error("Pure CDP run error: %s", e)
            self._put_control({"type": "STATE", "state": "ERROR", "error": str(e)})
        finally:
            self._pure_cdp = None
            self._put_control({"type": "STATE", "state": "CLOSED"})

    def _connect_to_main_chrome(self, p) -> bool:
        channel = getattr(self.cfg, "chrome_channel", "chrome") or "chrome"
        custom_ud = os.environ.get("BROWSER_RECORDER_CHROME_USER_DATA_DIR", "").strip()
        ws_endpoint = self._wait_for_chrome_debug_endpoint()
        if not ws_endpoint:
            return False
        endpoint = ws_endpoint if custom_ud else channel

        self.browser = p.chromium.connect_over_cdp(endpoint, no_defaults=True, timeout=60000)
        if not self.running:
            try:
                self.browser.close()
            except Exception:
                pass
            return False
        if not self.browser.contexts:
            raise RuntimeError("Connected to Chrome over CDP, but no browser context was exposed.")
        self._cdp_attached = True
        self.context = self.browser.contexts[0]
        storage = getattr(self.recorder, "storage", None)
        if storage is not None and self.recorder.can_admit_new():
            enabled = self._enable_cdp_downloads(storage=storage)
            if enabled:
                logger.info(
                    "Connected in main_chrome mode: CDP download capture enabled "
                    "(Browser.setDownloadBehavior allowAndName)."
                )
            else:
                logger.warning(
                    "Connected in main_chrome mode (connect_over_cdp no_defaults=True): "
                    "download file capture is unsupported in this mode."
                )
        else:
            logger.info(
                "Connected in main_chrome mode: CDP download capture deferred until recording starts."
            )
            if storage is not None:
                self.apply_capabilities(storage)
        return True

    def _resolve_dialog_policy(self) -> str:
        raw = str(getattr(self.cfg, "dialog_policy", "auto") or "auto").strip().lower()
        is_headless = bool(getattr(self.cfg, "headless", True))
        if raw == "auto":
            policy = "auto_safe" if is_headless else "observe_cdp"
        elif raw in _VALID_DIALOG_POLICIES:
            policy = raw
        else:
            logger.warning("Unknown dialog_policy %r; falling back to auto", raw)
            policy = "auto_safe" if is_headless else "observe_cdp"
        if policy == "observe_cdp" and not getattr(self.cfg, "enable_cdp", True):
            logger.warning("dialog_policy='observe_cdp' requires enable_cdp=True; falling back to auto_safe")
            return "auto_safe"
        return policy

    def apply_capabilities(self, storage) -> None:
        """Apply browser-mode/config capability flags onto a session StorageManager."""
        if storage is None:
            return
        if self.browser_mode == "main_chrome_cdp":
            storage.set_capabilities({
                "downloads": "unsupported_pure_cdp",
                "shadow_dom": "disabled_pure_cdp",
                "interactions": "disabled_pure_cdp",
                "mutations": "disabled_pure_cdp",
                "runtime_enable": False,
            })
            return
        self._worker_storage_ref = storage
        worker_cap = (
            "disabled"
            if not getattr(self.cfg, "enable_worker_capture", True)
            else (
                "lifecycle_only"
                if self._worker_cdp.mode == "lifecycle_only"
                else "supported"
            )
        )
        caps = {
            "shadow_dom": "open_and_new_closed" if self.cfg.enable_dom_snapshots else "disabled",
            "console": "supported" if getattr(self.cfg, "enable_console_capture", True) else "disabled",
            "dialogs": "supported" if getattr(self.cfg, "enable_dialog_capture", True) else "disabled",
            "web_storage": "supported" if getattr(self.cfg, "enable_web_storage_capture", True) else "disabled",
            "indexeddb": "supported" if getattr(self.cfg, "enable_indexeddb_capture", True) else "disabled",
            "cache_storage": "supported" if getattr(self.cfg, "enable_cache_storage_capture", True) else "disabled",
            "cookies_live": "supported" if (getattr(self.cfg, "save_cookies", True) and getattr(self.cfg, "enable_live_cookies", True)) else "disabled",
            "sse": "supported" if getattr(self.cfg, "enable_sse_capture", True) else "disabled",
            "workers": worker_cap,
            "messaging": "supported" if getattr(self.cfg, "enable_messaging_capture", True) else "disabled",
            "webrtc": "supported" if getattr(self.cfg, "enable_webrtc_capture", True) else "disabled",
            "screenshots": "supported" if str(getattr(self.cfg, "screenshot_mode", "off") or "off").lower() != "off" else "disabled",
            "screencast": (
                ("supported" if getattr(self.cfg, "enable_cdp", True) else "unsupported_no_cdp")
                if getattr(self.cfg, "enable_screencast", False)
                else "disabled"
            ),
            "timing": "supported" if getattr(self.cfg, "enable_timing_capture", True) else "disabled",
            "env_metadata": "supported" if getattr(self.cfg, "enable_env_metadata", True) else "disabled",
            "tls_security": "supported" if getattr(self.cfg, "enable_cdp", True) else "disabled",
        }
        if self._cdp_attached:
            caps["downloads"] = (
                "supported_cdp_behavior"
                if self._cdp_download_capture_active
                else "unsupported_main_chrome_no_defaults"
            )
        else:
            caps["downloads"] = "supported"
        storage.set_capabilities(caps)
        if (
            self._cdp_attached
            and self.browser is not None
            and self.is_alive()
            and threading.current_thread() is not self
            and storage is not self._cdp_download_storage_ref
        ):
            self._enqueue_command(
                {"action": "enable_cdp_downloads", "storage": storage},
                critical=True,
            )
        if (
            self.browser_mode != "main_chrome_cdp"
            and getattr(self.cfg, "enable_worker_capture", True)
            and self.is_alive()
            and threading.current_thread() is not self
            and self.context is not None
        ):
            self._enqueue_command(
                {"action": "enable_worker_cdp", "storage": storage},
                critical=True,
            )
        
    def run(self):
        logger.debug("BROWSER MANAGER RUN THREAD STARTED")
        self._put_control({"type": "STATE", "state": "STARTING"})
        if self.browser_mode == "main_chrome_cdp":
            self._run_pure_cdp()
            return
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as e:
            logger.error(f"Playwright import failed: {e}")
            self._put_control({"type": "STATE", "state": "ERROR", "error": str(e)})
            self._put_control({"type": "STATE", "state": "CLOSED"})
            return
        with sync_playwright() as p:
            self.playwright = p
            try:
                if self.browser_mode == "main_chrome":
                    connected = self._connect_to_main_chrome(p)
                    if not connected:
                        return
                else:
                    # ignore_https_errors should be False by default per requirements
                    args = ['--disable-popup-blocking']
                    ignore_default_args = None
                    
                    if getattr(self.cfg, 'enable_stealth_mode', False):
                        args.extend([
                            '--disable-blink-features=AutomationControlled',
                            '--disable-infobars',
                        ])
                        ignore_default_args = ['--enable-automation']

                    if self.cfg.extension_path:
                        args.extend([
                            f'--disable-extensions-except={self.cfg.extension_path}',
                            f'--load-extension={self.cfg.extension_path}'
                        ])
                        self.browser = None
                        self.context = p.chromium.launch_persistent_context(
                            self.cfg.user_data_dir or "./user_data",
                            headless=self.cfg.headless,
                            args=args,
                            ignore_default_args=ignore_default_args,
                            ignore_https_errors=False, accept_downloads=True
                        )
                    else:
                        self.browser = p.chromium.launch(
                            headless=self.cfg.headless,
                            args=args,
                            ignore_default_args=ignore_default_args
                        )
                        self.context = self.browser.new_context(ignore_https_errors=False, accept_downloads=True)

                    if getattr(self.cfg, 'enable_stealth_mode', False) and Stealth:
                        Stealth().apply_stealth_sync(self.context)
                    storage = getattr(self.recorder, "storage", None)
                    if storage is not None:
                        self.apply_capabilities(storage)
                
                if self.cfg.enable_dom_snapshots:
                    self.context.add_init_script(SHADOW_TRACKER_JS)
                    self.context.add_init_script(DOM_SERIALIZER_JS)
                    self.context.expose_binding("notify_dom_snapshot", self._on_dom_snapshot_trigger)
                    self.context.add_init_script(SPA_DOM_SNAPSHOT_JS)

                if getattr(self.cfg, "enable_web_storage_capture", True):
                    self.context.expose_binding("record_web_storage", self._on_web_storage_event)
                    self.context.add_init_script(WEB_STORAGE_HOOK_JS)

                if (
                    self.browser_mode != "main_chrome_cdp"
                    and getattr(self.cfg, "enable_indexeddb_capture", True)
                    and getattr(self.cfg, "enable_indexeddb_mutations", True)
                ):
                    self.context.expose_binding("record_indexeddb_mutation", self._on_indexeddb_mutation)
                    self.context.add_init_script(INDEXEDDB_HOOK_JS)

                if (
                    self.browser_mode != "main_chrome_cdp"
                    and getattr(self.cfg, "enable_timing_capture", True)
                ):
                    self.context.expose_binding("record_timing_vitals", self._on_timing_vitals)
                    self.context.add_init_script(WEB_VITALS_OBSERVER_JS)

                if getattr(self.cfg, "enable_messaging_capture", True):
                    self.context.expose_binding("record_messaging", self._on_messaging_event)
                    self.context.add_init_script(MESSAGING_HOOK_JS)

                if getattr(self.cfg, "enable_webrtc_capture", True):
                    self.context.expose_binding("record_webrtc", self._on_webrtc_event)
                    self.context.add_init_script(WEBRTC_HOOK_JS)

                if self.cfg.enable_interactions:
                    self.context.expose_binding("record_interaction", self._on_interaction)
                    self.context.expose_binding("record_mutation", self._on_mutation)
                    self.context.add_init_script("""
(() => {
    const MAX_NODE_HTML = 4096;
    const MAX_MUTATION_HTML = 16384;
    const MAX_ATTR_OR_TEXT = 2048;
    const MAX_CLIPBOARD_LEN = 65536;
    const MUTATION_IDLE_MS = 250;
    const THROTTLE_MS = 100;

    function truncStr(s, maxLen) {
        const str = String(s);
        if (str.length > maxLen) {
            return { value: str.slice(0, maxLen), truncated: true };
        }
        return { value: str, truncated: false };
    }

    function previewNode(node, maxLen) {
        if (!node || maxLen <= 0) return { value: '', truncated: Boolean(node && maxLen <= 0) };
        let raw = '';
        if (node.nodeType === Node.ELEMENT_NODE) {
            raw = node.outerHTML || '';
        } else if (node.nodeType === Node.TEXT_NODE) {
            raw = node.nodeValue === null ? '' : String(node.nodeValue);
        } else if (node.nodeType === Node.COMMENT_NODE) {
            raw = '<!--' + (node.nodeValue === null ? '' : String(node.nodeValue)) + '-->';
        } else {
            return { value: '', truncated: false };
        }
        return truncStr(raw, maxLen);
    }

    function previewNodeList(nodeList, budget) {
        const items = [];
        let truncated = false;
        let remaining = budget;
        if (nodeList) {
            for (const node of nodeList) {
                if (remaining <= 0) {
                    truncated = true;
                    break;
                }
                const limit = Math.min(MAX_NODE_HTML, remaining);
                const res = previewNode(node, limit);
                if (res.value) {
                    items.push(res.value);
                    remaining -= res.value.length;
                }
                if (res.truncated) {
                    truncated = true;
                }
            }
        }
        return { html: items, remaining: remaining, truncated: truncated };
    }

    // 1. Non-mutating Stable Identity Assignment (WeakMap — never mutates DOM attributes)
    const nodeIds = new WeakMap();
    let nextId = 1;
    function getNodeId(node) {
        if (!node || node.nodeType !== Node.ELEMENT_NODE) return null;
        let id = nodeIds.get(node);
        if (!id) {
            id = (nextId++).toString();
            nodeIds.set(node, id);
        }
        return id;
    }
    function assignId(node) {
        if (node && node.nodeType === Node.ELEMENT_NODE) {
            getNodeId(node);
            for (let child of node.childNodes) {
                assignId(child);
            }
        }
    }
    try {
        Object.defineProperty(window, '__recorder_getNodeId', {
            value: getNodeId,
            configurable: true,
            enumerable: false
        });
    } catch (e) {}

    // Shared history.pushState/replaceState hook registry (avoids double-wrapping)
    function ensureHistoryHooks() {
        let hooks = window.__recorder_historyHooks;
        if (!hooks) {
            hooks = { before: [], after: [], installed: false };
            try {
                Object.defineProperty(window, '__recorder_historyHooks', {
                    value: hooks,
                    configurable: true,
                    enumerable: false
                });
            } catch (e) {
                window.__recorder_historyHooks = hooks;
            }
        }
        if (!hooks.installed && window.history) {
            hooks.installed = true;
            for (const methodName of ['pushState', 'replaceState']) {
                const orig = window.history[methodName];
                if (typeof orig !== 'function') continue;
                window.history[methodName] = function(...args) {
                    for (const fn of hooks.before) {
                        try { fn(methodName); } catch (e) {}
                    }
                    const res = orig.apply(this, args);
                    for (const fn of hooks.after) {
                        try { fn(methodName); } catch (e) {}
                    }
                    return res;
                };
            }
        }
        return hooks;
    }

    // 2. Shadow DOM support (non-mutating, coordinates with SHADOW_TRACKER_JS)
    try {
        Object.defineProperty(window, '__recorder_observeShadowRoot', {
            value: observeMutations,
            configurable: true,
            enumerable: false
        });
    } catch (e) {
        window.__recorder_observeShadowRoot = observeMutations;
    }
    if (!window.__recorder_shadowTrackerInstalled) {
        const originalAttachShadow = Element.prototype.attachShadow;
        if (typeof originalAttachShadow === 'function') {
            Element.prototype.attachShadow = function(init) {
                const shadowRoot = originalAttachShadow.call(this, init);
                observeMutations(shadowRoot);
                return shadowRoot;
            };
        }
    }

    // 3. Mutation Tracking (bounded previews + oldValue + idle/unload/SPA flush)
    let pendingMutations = [];
    let mutationFlushTimer = null;
    const observedRoots = new WeakSet();
    const activeObservers = [];

    function scheduleMutationFlush() {
        if (mutationFlushTimer !== null) {
            clearTimeout(mutationFlushTimer);
        }
        mutationFlushTimer = setTimeout(() => {
            mutationFlushTimer = null;
            flushMutations();
        }, MUTATION_IDLE_MS);
    }

    function processMutationRecords(mutations) {
        for (let m of mutations) {
            if (m.type === 'childList') {
                for (let n of m.addedNodes) assignId(n);
                const added = previewNodeList(m.addedNodes, MAX_MUTATION_HTML);
                const removed = previewNodeList(m.removedNodes, added.remaining);
                pendingMutations.push({
                    type: 'childList',
                    target_id: getNodeId(m.target),
                    added_count: m.addedNodes.length,
                    removed_count: m.removedNodes.length,
                    added_html: added.html,
                    removed_html: removed.html,
                    truncated: added.truncated || removed.truncated
                });
            } else if (m.type === 'attributes') {
                const rawNewVal = m.target.getAttribute ? m.target.getAttribute(m.attributeName) : null;
                const rawOldVal = m.oldValue;
                const newRes = rawNewVal === null ? { value: null, truncated: false } : truncStr(rawNewVal, MAX_ATTR_OR_TEXT);
                const oldRes = rawOldVal === null ? { value: null, truncated: false } : truncStr(rawOldVal, MAX_ATTR_OR_TEXT);
                const entry = {
                    type: 'attributes',
                    target_id: getNodeId(m.target),
                    attr: m.attributeName,
                    val: newRes.value,
                    old_val: oldRes.value
                };
                if (newRes.truncated || oldRes.truncated) {
                    entry.truncated = true;
                }
                pendingMutations.push(entry);
            } else if (m.type === 'characterData') {
                const parent = m.target.parentNode;
                // Compute ordinal of this text node among all parent childNodes.
                // This disambiguates multiple sibling text nodes sharing the same parent target_id.
                let child_index = null;
                if (parent) {
                    child_index = Array.from(parent.childNodes).indexOf(m.target);
                }
                const rawText = m.target.nodeValue;
                const rawOldText = m.oldValue;
                const textRes = rawText === null ? { value: null, truncated: false } : truncStr(rawText, MAX_ATTR_OR_TEXT);
                const oldRes = rawOldText === null ? { value: null, truncated: false } : truncStr(rawOldText, MAX_ATTR_OR_TEXT);
                const entry = {
                    type: 'characterData',
                    target_id: getNodeId(parent),
                    child_index: child_index,
                    text: textRes.value,
                    old_text: oldRes.value
                };
                if (textRes.truncated || oldRes.truncated) {
                    entry.truncated = true;
                }
                pendingMutations.push(entry);
            }
        }
    }

    function observeMutations(root) {
        if (!root || observedRoots.has(root)) return;
        observedRoots.add(root);
        const observer = new MutationObserver((mutations) => {
            processMutationRecords(mutations);
            if (pendingMutations.length > 50) {
                flushMutations(); // Batch threshold
            } else if (pendingMutations.length > 0) {
                scheduleMutationFlush();
            }
        });
        observer.observe(root, {
            childList: true,
            attributes: true,
            attributeOldValue: true,
            characterData: true,
            characterDataOldValue: true,
            subtree: true
        });
        if (typeof WeakRef === 'function') {
            activeObservers.push(new WeakRef(observer));
        } else {
            activeObservers.push({ deref: () => observer });
        }
    }

    function drainObserverRecords() {
        for (let i = activeObservers.length - 1; i >= 0; i--) {
            const obs = activeObservers[i].deref();
            if (!obs) {
                activeObservers.splice(i, 1);
                continue;
            }
            const recs = obs.takeRecords();
            if (recs && recs.length > 0) {
                processMutationRecords(recs);
            }
        }
    }

    function flushMutations() {
        if (mutationFlushTimer !== null) {
            clearTimeout(mutationFlushTimer);
            mutationFlushTimer = null;
        }
        drainObserverRecords();
        if (pendingMutations.length > 0 && window.record_mutation) {
            const batch = pendingMutations;
            pendingMutations = [];
            window.record_mutation(batch).catch(() => {});
        }
    }

    // Flush before SPA route changes, on unload, and when tab becomes hidden
    ensureHistoryHooks().before.push(flushMutations);
    window.addEventListener('popstate', flushMutations, { capture: true, passive: true });
    window.addEventListener('hashchange', flushMutations, { capture: true, passive: true });
    document.addEventListener('visibilitychange', () => {
        if (document.visibilityState === 'hidden') {
            flushMutations();
        }
    }, { capture: true, passive: true });

    // Initial setup
    document.addEventListener('DOMContentLoaded', () => {
        if (document.documentElement) assignId(document.documentElement);
        observeMutations(document);
    });
    // In case script loads after DOMContentLoaded
    if (document.documentElement) {
        assignId(document.documentElement);
        observeMutations(document);
    } else {
        observeMutations(document);
    }

    // 4. Interaction Tracking (expanded events + 100ms leading/trailing throttle)
    const eventsToCapture = [
        'click', 'dblclick', 'mousedown', 'mouseup',
        'pointerdown', 'pointerup', 'pointermove', 'pointercancel',
        'touchstart', 'touchmove', 'touchend', 'touchcancel',
        'dragstart', 'dragover', 'dragend', 'drop',
        'wheel', 'contextmenu',
        'keydown', 'keyup', 'input', 'change', 'submit',
        'scroll', 'resize', 'visibilitychange', 'selectionchange',
        'focus', 'blur', 'mouseenter', 'mouseleave',
        'copy', 'cut', 'paste'
    ];
    const throttledEvents = new Set([
        'pointermove', 'touchmove', 'wheel', 'dragover',
        'scroll', 'resize', 'selectionchange'
    ]);
    const coordEvents = new Set([
        'click', 'dblclick', 'mousedown', 'mouseup',
        'pointerdown', 'pointerup', 'pointermove', 'pointercancel',
        'dragstart', 'dragover', 'dragend', 'drop',
        'wheel', 'contextmenu', 'mouseenter', 'mouseleave'
    ]);
    const touchEvents = new Set(['touchstart', 'touchmove', 'touchend', 'touchcancel']);
    const throttleState = {};

    function emitInteraction(payload) {
        // Flush mutations before interaction
        flushMutations();
        if (window.record_interaction) {
            window.record_interaction(payload).catch(() => {});
        }
    }

    function flushThrottledInteractions() {
        for (const evType of Object.keys(throttleState)) {
            const st = throttleState[evType];
            if (st.timer !== null) {
                clearTimeout(st.timer);
                st.timer = null;
            }
            if (st.pendingPayload) {
                const p = st.pendingPayload;
                st.pendingPayload = null;
                st.lastTime = Date.now();
                emitInteraction(p);
            }
        }
    }

    function flushAllPending() {
        flushThrottledInteractions();
        flushMutations();
    }
    window.addEventListener('pagehide', flushAllPending, { capture: true, passive: true });
    window.addEventListener('beforeunload', flushAllPending, { capture: true, passive: true });

    function getCssSelector(el) {
        if (!(el instanceof Element)) return '';
        let path = [];
        while (el && el.nodeType === Node.ELEMENT_NODE) {
            let selector = el.nodeName.toLowerCase();
            if (el.id) {
                selector += '#' + el.id;
                path.unshift(selector);
                break;
            } else {
                let sib = el, nth = 1;
                while (sib = sib.previousElementSibling) {
                    if (sib.nodeName.toLowerCase() == selector) nth++;
                }
                if (nth != 1) selector += ":nth-of-type("+nth+")";
            }
            path.unshift(selector);
            el = el.parentNode;
        }
        return path.join(" > ");
    }

    function interactionHandler(event) {
        // Shadow DOM: use composedPath to get the true target inside shadow root
        const target = (event.composed && typeof event.composedPath === 'function' && event.composedPath().length > 0)
            ? event.composedPath()[0]
            : event.target;

        let targetTag = 'unknown';
        if (target === window) {
            targetTag = 'window';
        } else if (target === document) {
            targetTag = 'document';
        } else if (target && target.tagName) {
            targetTag = target.tagName.toLowerCase();
        }
        const isElement = Boolean(target && target.nodeType === Node.ELEMENT_NODE);
        const targetSelector = isElement ? getCssSelector(target) : '';
        const targetId = getNodeId(target);
        const targetText = (isElement && target.innerText) ? String(target.innerText).substring(0, 100) : '';

        let targetValue = null;
        let files = null;
        if (targetTag === 'input' || targetTag === 'textarea' || targetTag === 'select') {
            const inputType = String(target.type || '').toLowerCase();
            if (inputType === 'checkbox' || inputType === 'radio') {
                targetValue = target.checked ? 'true' : 'false';
            } else if (inputType === 'file') {
                targetValue = target.value;
                if (target.files) {
                    files = Array.from(target.files).map(f => ({
                        name: f.name,
                        size: f.size,
                        type: f.type,
                        last_modified: f.lastModified
                    }));
                }
            } else {
                targetValue = target.value;
            }
        } else if (isElement && target.isContentEditable) {
            targetValue = typeof target.innerText === 'string' ? target.innerText : (target.textContent || '');
        }

        let coordinates = null;
        if (coordEvents.has(event.type)) {
            if (typeof event.clientX === 'number' && typeof event.clientY === 'number') {
                coordinates = { x: event.clientX, y: event.clientY };
            }
        } else if (touchEvents.has(event.type)) {
            const t = (event.touches && event.touches.length > 0)
                ? event.touches[0]
                : (event.changedTouches && event.changedTouches.length > 0 ? event.changedTouches[0] : null);
            if (t) {
                coordinates = { x: t.clientX, y: t.clientY };
            }
        }

        let scrollX = null, scrollY = null;
        if (event.type === 'scroll') {
            scrollX = (target === document || target === window)
                ? window.scrollX
                : (target && typeof target.scrollLeft === 'number' ? target.scrollLeft : 0);
            scrollY = (target === document || target === window)
                ? window.scrollY
                : (target && typeof target.scrollTop === 'number' ? target.scrollTop : 0);
        }

        let key = null;
        let keyCode = null;
        let repeat = null;
        let modifiers = null;
        if (event.type === 'keydown' || event.type === 'keyup') {
            key = event.key;
            keyCode = event.code || null;
            repeat = Boolean(event.repeat);
            modifiers = {
                ctrl: Boolean(event.ctrlKey),
                shift: Boolean(event.shiftKey),
                alt: Boolean(event.altKey),
                meta: Boolean(event.metaKey)
            };
        }

        let clipboardData = null;
        if (event.type === 'paste') {
            try {
                const rawClip = event.clipboardData ? event.clipboardData.getData('text/plain') : '';
                clipboardData = rawClip ? truncStr(rawClip, MAX_CLIPBOARD_LEN).value : '';
            } catch (e) {
                clipboardData = '';
            }
        } else if (event.type === 'copy' || event.type === 'cut') {
            try {
                let rawClip = '';
                if (event.clipboardData) {
                    rawClip = event.clipboardData.getData('text/plain') || '';
                }
                if (!rawClip && window.getSelection) {
                    rawClip = String(window.getSelection() || '');
                }
                clipboardData = rawClip ? truncStr(rawClip, MAX_CLIPBOARD_LEN).value : '';
            } catch (e) {
                clipboardData = '';
            }
        }

        const payload = {
            event_type: event.type,
            target_tag: targetTag,
            target_selector: targetSelector,
            target_id: targetId,
            target_text: targetText,
            target_value: targetValue,
            coordinates: coordinates,
            scroll_x: scrollX,
            scroll_y: scrollY,
            key: key,
            key_code: keyCode,
            repeat: repeat,
            modifiers: modifiers,
            clipboard_data: clipboardData,
            files: files,
            is_trusted: event.isTrusted
        };

        if (throttledEvents.has(event.type)) {
            const now = Date.now();
            let st = throttleState[event.type];
            if (!st) {
                st = throttleState[event.type] = { lastTime: 0, timer: null, pendingPayload: null };
            }
            const elapsed = now - st.lastTime;
            if (elapsed >= THROTTLE_MS) {
                if (st.timer !== null) {
                    clearTimeout(st.timer);
                    st.timer = null;
                    st.pendingPayload = null;
                }
                st.lastTime = now;
                emitInteraction(payload);
            } else {
                st.pendingPayload = payload;
                if (st.timer === null) {
                    st.timer = setTimeout(() => {
                        st.timer = null;
                        const p = st.pendingPayload;
                        st.pendingPayload = null;
                        if (p) {
                            st.lastTime = Date.now();
                            emitInteraction(p);
                        }
                    }, THROTTLE_MS - elapsed);
                }
            }
            return;
        }

        emitInteraction(payload);
    }

    eventsToCapture.forEach(ev => {
        window.addEventListener(ev, interactionHandler, { capture: true, passive: true });
    });

    // Non-blocking filechooser tracking (never suppresses native OS file picker)
    window.addEventListener('click', (event) => {
        const target = (event.composed && typeof event.composedPath === 'function' && event.composedPath().length > 0)
            ? event.composedPath()[0]
            : event.target;
        if (target && target.tagName && target.tagName.toLowerCase() === 'input'
                && String(target.type || '').toLowerCase() === 'file') {
            let chooserMeta = '';
            try {
                chooserMeta = JSON.stringify({
                    accept: target.accept || '',
                    multiple: Boolean(target.multiple)
                });
            } catch (e) {}
            emitInteraction({
                event_type: 'filechooser',
                target_tag: 'input',
                target_selector: getCssSelector(target),
                target_id: getNodeId(target),
                target_text: '',
                target_value: chooserMeta,
                coordinates: null,
                scroll_x: null,
                scroll_y: null,
                key: null,
                key_code: null,
                repeat: null,
                modifiers: null,
                clipboard_data: null,
                files: null,
                is_trusted: event.isTrusted
            });
        }
    }, { capture: true, passive: true });

    window.addEventListener('cancel', (event) => {
        const target = (event.composed && typeof event.composedPath === 'function' && event.composedPath().length > 0)
            ? event.composedPath()[0]
            : event.target;
        if (target && target.tagName && target.tagName.toLowerCase() === 'input'
                && String(target.type || '').toLowerCase() === 'file') {
            emitInteraction({
                event_type: 'filechooser_cancel',
                target_tag: 'input',
                target_selector: getCssSelector(target),
                target_id: getNodeId(target),
                target_text: '',
                target_value: null,
                coordinates: null,
                scroll_x: null,
                scroll_y: null,
                key: null,
                key_code: null,
                repeat: null,
                modifiers: null,
                clipboard_data: null,
                files: null,
                is_trusted: event.isTrusted
            });
        }
    }, { capture: true, passive: true });

    if (typeof window.showOpenFilePicker === 'function' && !window.__recorder_filePickerWrapped) {
        try {
            Object.defineProperty(window, '__recorder_filePickerWrapped', {
                value: true,
                writable: false,
                configurable: false,
                enumerable: false
            });
            const origPicker = window.showOpenFilePicker;
            window.showOpenFilePicker = function(...args) {
                let chooserMeta = '';
                try { chooserMeta = JSON.stringify(args[0] || {}); } catch (e) {}
                emitInteraction({
                    event_type: 'filechooser',
                    target_tag: 'window',
                    target_selector: '',
                    target_id: null,
                    target_text: 'showOpenFilePicker',
                    target_value: chooserMeta,
                    coordinates: null,
                    scroll_x: null,
                    scroll_y: null,
                    key: null,
                    key_code: null,
                    repeat: null,
                    modifiers: null,
                    clipboard_data: null,
                    files: null,
                    is_trusted: false
                });
                const p = origPicker.apply(this, args);
                if (p && typeof p.then === 'function') {
                    p.then(null, (err) => {
                        if (err && err.name === 'AbortError') {
                            emitInteraction({
                                event_type: 'filechooser_cancel',
                                target_tag: 'window',
                                target_selector: '',
                                target_id: null,
                                target_text: 'showOpenFilePicker',
                                target_value: null,
                                coordinates: null,
                                scroll_x: null,
                                scroll_y: null,
                                key: null,
                                key_code: null,
                                repeat: null,
                                modifiers: null,
                                clipboard_data: null,
                                files: null,
                                is_trusted: false
                            });
                        }
                    });
                }
                return p;
            };
        } catch (e) {}
    }
})();
""")
                
                self.context.on("page", self.on_page)

                if self._cdp_attached:
                    for existing_page in list(self.context.pages):
                        self.on_page(existing_page)
                    page = self.context.new_page()
                    self.on_page(page)
                    self._opened_own_page = page
                else:
                    if self.context.pages:
                        page = self.context.pages[0]
                        self.on_page(page)
                    else:
                        page = self.context.new_page()

                # Attach CDP session(s) outside the context.on("page") callback
                # so Playwright delivers all CDP Network/Page events reliably.
                self._drain_commands()

                self._put_control({"type": "STATE", "state": "READY"})

                # Track the primary page so command handlers always target the right page
                self.primary_page = page

                if self.start_url and self.running:
                    # Give callers/tests a short window after READY to start recording before initial navigation
                    page.wait_for_timeout(1000)
                    if self.running:
                        logger.debug("Navigating to %s", self.start_url)
                        page.goto(self.start_url)
                        logger.debug("Navigated successfully")
                elif not self._cdp_attached and self.running:
                    page.wait_for_timeout(1000)
                    if self.running:
                        page.goto("about:blank")

                last_cdp_reconcile = time.monotonic()
                last_cookie_poll = time.monotonic()
                last_screenshot_poll = time.monotonic()
                while self.running:
                    if self._cdp_attached:
                        if not self.browser or not self.browser.is_connected():
                            break
                    elif not self.context.pages:
                        break

                    self._drain_commands()

                    now_mono = time.monotonic()
                    if (now_mono - last_cdp_reconcile) >= 0.5:
                        last_cdp_reconcile = now_mono
                        try:
                            self.recorder.reconcile_cdp_only(now=now_mono)
                        except Exception as exc:
                            logger.debug(f"reconcile_cdp_only tick failed: {exc}")

                    if (now_mono - last_cookie_poll) >= 1.5:
                        last_cookie_poll = now_mono
                        try:
                            self._poll_live_cookies()
                        except Exception as exc:
                            logger.debug(f"live cookie poll tick failed: {exc}")

                    ss_mode = str(getattr(self.cfg, "screenshot_mode", "off") or "off").lower()
                    if ss_mode == "interval":
                        interval_s = max(0.25, float(getattr(self.cfg, "screenshot_interval_ms", 2000)) / 1000.0)
                        if (now_mono - last_screenshot_poll) >= interval_s:
                            last_screenshot_poll = now_mono
                            pg = self.primary_page
                            if pg is not None and not pg.is_closed():
                                self._capture_screenshot(pg, getattr(pg, "_page_id", "unknown"), "interval")

                    if not self.running:
                        break

                    try:
                        pg = self.primary_page
                        if pg and not pg.is_closed():
                            pg.wait_for_timeout(100)
                        elif self.context.pages:
                            self.context.pages[0].wait_for_timeout(100)
                        else:
                            time.sleep(0.1)
                    except Exception:
                        if self._cdp_attached and (not self.browser or not self.browser.is_connected()):
                            break
                        if not self._cdp_attached and not self.context.pages:
                            break
                        time.sleep(0.1)
                # Only drain priority commands on stop so queued capture_dom backlog never stalls teardown
                if self.running:
                    self._drain_commands()
                else:
                    self._drain_priority_commands()
            except Exception as e:
                logger.error(f"Browser thread error: {e}")
                self._put_control({"type": "STATE", "state": "ERROR", "error": str(e)})
            finally:
                try:
                    if self.context:
                        if self.running and self.cfg.enable_dom_snapshots and self.recorder.can_admit_new():
                            for page in list(self.context.pages):
                                page_id = getattr(page, '_page_id', 'unknown')
                                try:
                                    self.capture_all_frames(page, page_id, "shutdown")
                                except Exception:
                                    pass
                        if self.running and self.recorder.can_admit_new():
                            for page in list(self.context.pages):
                                page_id = getattr(page, '_page_id', 'unknown')
                                try:
                                    self._collect_page_storage_now(page, page_id, "shutdown")
                                except Exception:
                                    pass

                        self._collect_cookies_now()
                        self._drain_priority_commands(exiting=True)
                        for pending_pid in list(self._pending_dialogs.keys()):
                            self._flush_pending_dialog(pending_pid, action="unknown_open_at_close")

                        self._stop_all_screencasts()
                        self._worker_cdp.close()
                        self._disable_cdp_downloads()

                        if self._cdp_attached:
                            if self.start_url and self._opened_own_page and not self._opened_own_page.is_closed():
                                try:
                                    self._opened_own_page.close()
                                except Exception:
                                    pass
                        else:
                            self.context.close()
                    else:
                        self._drain_priority_commands(exiting=True)
                    if self.browser:
                        self.browser.close()
                except Exception:
                    self._drain_priority_commands(exiting=True)
                storage = getattr(self.recorder, "storage", None)
                if storage is not None:
                    cmd_metrics = self.take_command_metrics()
                    with storage.lock:
                        merged_cmd = {
                            k: int(storage.runtime_metrics.get(k, 0) or 0) + int(v or 0)
                            for k, v in cmd_metrics.items()
                        }
                    storage.update_runtime_metrics(merged_cmd)
                self._put_control({"type": "STATE", "state": "CLOSED"})
                
    def _drain_priority_commands(self, exiting: bool = False):
        while True:
            try:
                cmd = self._priority_commands.get_nowait()
            except queue.Empty:
                break
            action = cmd.get("action")
            if action == "snapshot_cookies":
                done = cmd.get("event")
                result = cmd.get("result")
                try:
                    if exiting:
                        if isinstance(result, dict):
                            result["error"] = "Browser thread exiting"
                    else:
                        self._collect_cookies_now()
                except Exception as exc:
                    if isinstance(result, dict):
                        result["error"] = str(exc)
                finally:
                    if done is not None:
                        done.set()
            elif action == "snapshot_final_state":
                done = cmd.get("event")
                result = cmd.get("result")
                try:
                    if exiting:
                        if isinstance(result, dict):
                            result["error"] = "Browser thread exiting"
                    else:
                        self._collect_final_state_now()
                except Exception as exc:
                    if isinstance(result, dict):
                        result["error"] = str(exc)
                finally:
                    if done is not None:
                        done.set()

    def _drain_commands(self):
        self._drain_priority_commands()
        while True:
            if not self._priority_commands.empty():
                self._drain_priority_commands()
            if not self.running:
                break
            try:
                cmd = self.command_queue.get_nowait()
            except queue.Empty:
                break
            action = cmd.get("action")
            if action == "attach_cdp":
                self._attach_cdp_session(cmd.get("page"), cmd.get("page_id"))
            elif action == "capture_dom":
                reason = cmd.get("reason", "manual")
                nav_frame_id = cmd.get("nav_frame_id")
                dom_snapshot_id = cmd.get("dom_snapshot_id")
                nav_page_id = cmd.get("page_id")
                if self.context and self.context.pages:
                    for page in list(self.context.pages):
                        if page.is_closed():
                            continue
                        page_id = getattr(page, '_page_id', 'unknown')
                        if nav_page_id and nav_page_id != page_id:
                            continue
                        self.capture_all_frames(page, page_id, reason, nav_frame_id=nav_frame_id, dom_snapshot_id=dom_snapshot_id)
            elif action == "navigation":
                self._handle_navigation_event(cmd.get("page_id"), cmd.get("event"), is_within_document=False)
            elif action == "navigatedWithinDocument":
                self._handle_navigation_event(cmd.get("page_id"), cmd.get("event"), is_within_document=True)
            elif action == "navigation_failed":
                self._handle_navigation_failed(cmd.get("page_id"), cmd.get("event"))
            elif action == "evaluate":
                pg = self.primary_page
                if pg and not pg.is_closed():
                    try:
                        f_url = cmd.get("frame_url")
                        if f_url:
                            target_frame = next((f for f in pg.frames if f_url in f.url), None)
                            if target_frame:
                                target_frame.evaluate(cmd.get("js"))
                            else:
                                logger.error("Evaluate frame not found")
                        else:
                            pg.evaluate(cmd.get("js"))
                    except Exception as e:
                        logger.error(f"Evaluate error: {e}")
            elif action == "goto":
                pg = self.primary_page
                if pg and not pg.is_closed():
                    try:
                        pg.goto(cmd.get("url"))
                    except Exception as e:
                        logger.error(f"goto error: {e}")
            elif action == "go_back":
                pg = self.primary_page
                if pg and not pg.is_closed():
                    try:
                        pg.go_back()
                    except Exception as e:
                        logger.error(f"go_back error: {e}")
            elif action == "go_forward":
                pg = self.primary_page
                if pg and not pg.is_closed():
                    try:
                        pg.go_forward()
                    except Exception as e:
                        logger.error(f"go_forward error: {e}")
            elif action == "reload":
                pg = self.primary_page
                if pg and not pg.is_closed():
                    try:
                        pg.reload()
                    except Exception as e:
                        logger.error(f"reload error: {e}")
            elif action == "iframe_eval":
                pg = self.primary_page
                if pg and not pg.is_closed():
                    try:
                        pg.frame_locator("#ifr").evaluate(cmd.get("js"))
                    except Exception as e:
                        logger.error(f"iframe_eval error: {e}")
            elif action == "new_page":
                try:
                    new_pg = self.context.new_page()
                    new_pg_id = getattr(new_pg, '_page_id', None)
                    if new_pg_id and self.cfg.enable_cdp:
                        self._attach_cdp_session(new_pg, new_pg_id)
                    new_pg.wait_for_timeout(1000)
                    new_pg.goto(cmd.get("url"))
                except Exception as e:
                    logger.error(f"new_page error: {e}")
            elif action == "close_page":
                if len(self.context.pages) > 1:
                    try:
                        self.context.pages[-1].close()
                    except Exception as e:
                        logger.error(f"close_page error: {e}")
            elif action == "record_interaction":
                self._handle_interaction(cmd.get("source"), cmd.get("payload"))
            elif action == "record_mutation":
                self._handle_mutation(cmd.get("source"), cmd.get("payload"))
            elif action == "record_download":
                self._handle_download(cmd.get("page_id"), cmd.get("download"))
            elif action == "enable_cdp_downloads":
                self._enable_cdp_downloads(storage=cmd.get("storage"))
            elif action == "enable_worker_cdp":
                storage_arg = cmd.get("storage")
                if storage_arg is not None:
                    self._worker_storage_ref = storage_arg
                if self.browser_mode != "main_chrome_cdp" and getattr(self.cfg, "enable_worker_capture", True):
                    self._worker_cdp.re_enable(self.cdp_sessions)
            elif action == "capture_storage":
                target_pid = cmd.get("page_id")
                target_pg = self.pages_by_id.get(target_pid)
                if target_pg is not None and not target_pg.is_closed():
                    self._collect_page_storage_now(target_pg, target_pid, cmd.get("reason", "load"))
            elif action == "capture_meta":
                target_pid = cmd.get("page_id")
                target_pg = self.pages_by_id.get(target_pid)
                if target_pg is not None and not target_pg.is_closed():
                    reason = cmd.get("reason", "load")
                    self._capture_env_metadata(target_pg)
                    self._capture_timing_snapshot(target_pg, target_pid, reason)
                    ss_mode = str(getattr(self.cfg, "screenshot_mode", "off") or "off").lower()
                    if ss_mode == "navigation":
                        self._capture_screenshot(target_pg, target_pid, "navigation")

    def _attach_cdp_session(self, page, page_id):
        if not self.cfg.enable_cdp or not page or not page_id:
            return
        if page_id in self.cdp_sessions or page.is_closed():
            return
        try:
            import datetime
            cdp = self.context.new_cdp_session(page)
            self.cdp_sessions[page_id] = cdp
            cdp.on("Network.requestWillBeSent", lambda event: self._on_cdp_request(event, page_id))
            cdp.on("Network.requestWillBeSentExtraInfo", lambda event: self.recorder.attach_cdp_request_extra_info(event))
            cdp.on("Network.responseReceived", lambda event: self.recorder.attach_cdp_response(event))
            cdp.on("Network.responseReceivedExtraInfo", lambda event: self.recorder.attach_cdp_response_extra_info(event))
            cdp.on(
                "Network.loadingFinished",
                lambda event: self.recorder.attach_cdp_loading_finished(
                    event.get("requestId"),
                    encoded_data_length=event.get("encodedDataLength"),
                ),
            )
            cdp.on("Network.loadingFailed", lambda event: self.recorder.attach_cdp_loading_finished(event.get("requestId"), event.get("errorText")))
            cdp.on("Network.webSocketCreated", lambda event: self.recorder.attach_cdp_websocket(event.get("url"), event.get("requestId"), page_id, event))
            cdp.on("Network.webSocketWillSendHandshakeRequest", lambda event: self.recorder.attach_cdp_websocket_handshake(event.get("requestId"), True, event.get("request", {}).get("headers", {})))
            cdp.on("Network.webSocketHandshakeResponseReceived", lambda event: self.recorder.attach_cdp_websocket_handshake(event.get("requestId"), False, event.get("response", {}).get("headers", {}), event.get("response", {}).get("status"), event.get("response", {}).get("statusText")))
            cdp.on("Network.webSocketClosed", lambda event: self.recorder.attach_cdp_websocket_close(event.get("requestId"), datetime.datetime.now().isoformat(), event.get("reason"), event.get("code")))
            cdp.on("Network.webSocketFrameSent", lambda event: self.recorder.attach_cdp_websocket_frame(event.get("requestId"), "SENT", event.get("response", {})))
            cdp.on("Network.webSocketFrameReceived", lambda event: self.recorder.attach_cdp_websocket_frame(event.get("requestId"), "RECEIVED", event.get("response", {})))
            cdp.on("Page.frameNavigated", lambda event: self._enqueue_command({"action": "navigation", "page_id": page_id, "event": event}, critical=True))
            cdp.on("Page.navigatedWithinDocument", lambda event: self._enqueue_command({"action": "navigatedWithinDocument", "page_id": page_id, "event": event}, critical=True))
            if getattr(self.cfg, "enable_dialog_capture", True) and self._resolve_dialog_policy() == "observe_cdp":
                cdp.on("Page.javascriptDialogOpening", lambda event: self._on_cdp_dialog_opening(page_id, event))
                cdp.on("Page.javascriptDialogClosed", lambda event: self._on_cdp_dialog_closed(page_id, event))
            if getattr(self.cfg, "enable_sse_capture", True):
                cdp.on("Network.eventSourceMessageReceived", lambda event: self._on_cdp_sse_message(page_id, event))
            if self.browser_mode != "main_chrome_cdp" and getattr(self.cfg, "enable_worker_capture", True):
                self._worker_cdp.attach_page(page_id, cdp)
            cdp.send("Network.enable")
            cdp.send("Page.enable")
            self._start_screencast_on_page(page_id, cdp)
        except Exception as e:
            logger.warning(f"Could not attach CDP session to {page_id}: {e}")

    def _track_frame_id(self, page_id: Optional[str], frame_id: Optional[str]):
        if not page_id or not frame_id or frame_id == "unknown":
            return
        self._page_frame_ids.setdefault(page_id, set()).add(frame_id)

    def _purge_frame_state(self, frame_id: Optional[str], page_id: Optional[str] = None):
        if not frame_id or frame_id == "unknown":
            return
        self.frame_urls.pop(frame_id, None)
        self.latest_nav_id.pop(frame_id, None)
        self.latest_dom_id.pop(frame_id, None)
        if page_id is not None:
            frame_ids = self._page_frame_ids.get(page_id)
            if frame_ids is not None:
                frame_ids.discard(frame_id)
                if not frame_ids:
                    del self._page_frame_ids[page_id]

    def _on_frame_detached(self, page_id: str, frame):
        # Look up canonical CDP frame_id BEFORE removing from FrameRegistry.
        cdp_frame_id = self.recorder.frame_registry.get_cdp_frame_id(frame)
        self.recorder.frame_registry.remove_frame(frame)
        self._purge_frame_state(cdp_frame_id, page_id=page_id)

    def on_page(self, page):
        if getattr(page, '_page_id', None):
            return
        self.page_counter += 1
        page_id = f"page-{self.page_counter:03d}"
        page._page_id = page_id
        self.pages_by_id[page_id] = page
        if self.primary_page is None:
            self.primary_page = page

        opener_page_id = None
        try:
            opener_page = page.opener() if callable(getattr(page, "opener", None)) else None
            if opener_page is not None:
                opener_page_id = getattr(opener_page, "_page_id", None)
        except Exception:
            opener_page_id = None
        self._page_openers[page_id] = opener_page_id
        storage = getattr(self.recorder, "storage", None)
        if storage is not None and self.recorder.can_admit_new():
            import datetime
            init_url = None
            try:
                init_url = getattr(page, "url", None) or None
            except Exception:
                init_url = None
            storage.record_page_metadata(
                page_id,
                opener_page_id=opener_page_id,
                initial_url=init_url,
                created_time=datetime.datetime.now().isoformat(),
            )
        
        # Playwright Events
        page.on("request", lambda r: self.recorder.handle_request(r, page_id))
        page.on("response", lambda r: self.recorder.handle_response(r))
        page.on("requestfinished", lambda r: self.recorder.handle_request_finished(r))
        page.on("requestfailed", lambda r: self.recorder.handle_request_failed(r))
        page.on("close", lambda p: self._on_page_close(page_id))
        page.on("load", lambda p: self._enqueue_command({"action": "capture_dom", "reason": "initial_load", "page_id": page_id}, critical=False))
        if (
            getattr(self.cfg, "enable_web_storage_capture", True)
            or getattr(self.cfg, "enable_indexeddb_capture", True)
            or getattr(self.cfg, "enable_cache_storage_capture", True)
        ):
            page.on("load", lambda p: self._enqueue_command({"action": "capture_storage", "reason": "load", "page_id": page_id}, critical=False))
        if (
            getattr(self.cfg, "enable_timing_capture", True)
            or getattr(self.cfg, "enable_env_metadata", True)
            or str(getattr(self.cfg, "screenshot_mode", "off") or "off").lower() == "navigation"
        ):
            page.on("load", lambda p: self._enqueue_command({"action": "capture_meta", "reason": "load", "page_id": page_id}, critical=False))
        page.on("framedetached", lambda f: self._on_frame_detached(page_id, f))
        page.on("download", lambda d: self._on_download(page_id, d))
        if getattr(self.cfg, "enable_console_capture", True):
            page.on("console", lambda m: self._on_console_message(page_id, m))
            page.on("pageerror", lambda err: self._on_page_error(page_id, err))
            page.on("crash", lambda p: self._on_page_crash(page_id, p))
        if getattr(self.cfg, "enable_dialog_capture", True) and self._resolve_dialog_policy() != "observe_cdp":
            page.on("dialog", lambda d: self._on_playwright_dialog(page_id, d))
        if getattr(self.cfg, "enable_worker_capture", True):
            page.on("worker", lambda w: self._on_worker_attached(page_id, w))
        
        # Schedule CDP attachment outside the on("page") callback
        if self.cfg.enable_cdp:
            self._enqueue_command({"action": "attach_cdp", "page": page, "page_id": page_id}, critical=True)

    def _handle_navigation_event(self, page_id, event, is_within_document):
        frame = event.get("frame", {}) if not is_within_document else event
        is_main = frame.get("parentId") is None
        frame_id = frame.get("id") or frame.get("frameId") or "unknown"
        
        # Proactively map main frame for the navigating page (do not fall back to
        # primary_page — a queued event for a closed secondary tab would corrupt
        # primary_page's CDP frame_id). Also skip completely if page closed so
        # purged frame_urls / latest_nav_id / _page_frame_ids are never re-populated.
        target_page = self.pages_by_id.get(page_id)
        if target_page is None or target_page.is_closed():
            return
        if is_main:
            self.recorder.frame_registry.map_frame(target_page.main_frame, frame_id)

        if not self.recorder.can_admit_new():
            return

        to_url = frame.get("url", "")
        
        nav_type_cdp = event.get("type", "unknown") if not is_within_document else "navigatedWithinDocument"
        from_url = self.frame_urls.get(frame_id)
        self.frame_urls[frame_id] = to_url
        self._track_frame_id(page_id, frame_id)
        
        self.nav_counter += 1
        nav_id = f"nav-{self.nav_counter:06d}"
        
        import datetime
        from models import NavigationRecord
        
        reason = nav_type_cdp
        nav_type = "document_navigation"
        if is_within_document:
            nav_type = "history_push_state"
            reason = "history_api_or_anchor"

        dom_snapshot_id = None
        if self.cfg.enable_dom_snapshots:
            dom_snapshot_id = self.recorder.storage.get_next_dom_snapshot_id(page_id, frame_id)

        document_request_sequence = None
        loader_id = frame.get("loaderId")
        if loader_id and not is_within_document:
            document_request_sequence = self.recorder.loader_to_seq.get(loader_id)

        record = NavigationRecord(
            navigation_id=nav_id,
            page_id=page_id,
            frame_id=frame_id,
            timestamp=datetime.datetime.now().isoformat(),
            from_url=from_url,
            to_url=to_url,
            type=nav_type,
            reason=reason,
            status=None,
            success=True,
            document_request_sequence=document_request_sequence,
            dom_snapshot_id=dom_snapshot_id,
            error=None,
            opener_page_id=self._page_openers.get(page_id),
        )
        self.recorder.submit_storage_task(
            WriteTask(
                kind="navigation",
                payload=record,
                estimated_bytes=512,
                required=True,
                seq=document_request_sequence,
            )
        )
        self.latest_nav_id[frame_id] = nav_id
        self._track_frame_id(page_id, frame_id)
        
        # Request DOM snapshot for this navigation
        self._enqueue_command({"action": "capture_dom", "reason": "Navigation", "nav_id": nav_id, "nav_frame_id": frame_id, "dom_snapshot_id": dom_snapshot_id, "page_id": page_id}, critical=False)

    def _handle_navigation_failed(self, page_id, event):
        pass

    def _is_storage_capturable_url(self, url: str) -> bool:
        if not url:
            return False
        low = url.lower()
        return not low.startswith(("about:", "chrome:", "chrome-extension:", "devtools:", "edge:", "data:"))

    def _on_web_storage_event(self, source, payload) -> None:
        if not self.running or not self.recorder.can_admit_new():
            return
        if not getattr(self.cfg, "enable_web_storage_capture", True):
            return
        if not isinstance(payload, dict):
            return
        page = source.get("page") if isinstance(source, dict) else None
        page_id = getattr(page, "_page_id", "unknown") if page is not None else "unknown"
        import datetime
        with self.recorder.lock:
            self._storage_event_counter += 1
            eid = f"wst-{self._storage_event_counter:06d}"
        record = dict(payload)
        record["event_id"] = eid
        record["page_id"] = page_id
        record["timestamp"] = datetime.datetime.now().isoformat()
        self._submit_stream_event("web_storage", "web_storage.jsonl", record, required=False)

    def _capture_web_storage_snapshot(self, page, page_id: str, reason: str) -> None:
        if not getattr(self.cfg, "enable_web_storage_capture", True):
            return
        if not self.running or not self.recorder.can_admit_new():
            return
        try:
            snap = page.evaluate(WEB_STORAGE_SNAPSHOT_JS)
        except Exception as exc:
            logger.debug("web_storage snapshot failed for %s: %s", page_id, exc)
            return
        if not isinstance(snap, dict) or not snap.get("storages"):
            return
        if not self.recorder.can_admit_new():
            return
        import datetime
        with self.recorder.lock:
            self._storage_event_counter += 1
            eid = f"wst-{self._storage_event_counter:06d}"
        record = {
            "event_id": eid,
            "kind": "snapshot",
            "reason": reason,
            "page_id": page_id,
            "origin": snap.get("origin", ""),
            "timestamp": datetime.datetime.now().isoformat(),
            "storages": snap["storages"],
            "truncated": bool(snap.get("truncated", False)),
        }
        self._submit_stream_event("web_storage", "web_storage.jsonl", record, required=False)

    def _on_indexeddb_mutation(self, source, payload) -> None:
        if not self.running or not self.recorder.can_admit_new():
            return
        if self.browser_mode == "main_chrome_cdp":
            return
        if not getattr(self.cfg, "enable_indexeddb_capture", True):
            return
        if not getattr(self.cfg, "enable_indexeddb_mutations", True):
            return
        if not isinstance(payload, dict):
            return
        storage = getattr(self.recorder, "storage", None)
        page = source.get("page") if isinstance(source, dict) else None
        page_id = getattr(page, "_page_id", "unknown") if page is not None else "unknown"
        ts = datetime.datetime.now().isoformat()
        clean_payload = _sanitize_idb_mutation_payload(payload)
        safe_origin = _clamp_binding_str(payload.get("origin"), _MAX_TIMING_ORIGIN_LEN)
        emit_record = None
        with self.recorder.lock:
            if storage is not None:
                self._sync_storage_session_refs(storage)
            max_mut = max(0, int(getattr(self.cfg, "max_idb_mutations", 1000)))
            if self._idb_mutation_counter >= max_mut:
                if not self._idb_mutation_truncated_logged:
                    self._idb_mutation_truncated_logged = True
                    emit_record = {
                        "kind": "mutation",
                        "page_id": page_id,
                        "origin": safe_origin,
                        "timestamp": ts,
                        "truncated": True,
                        "truncation_reason": "max_idb_mutations",
                    }
            else:
                self._idb_mutation_counter += 1
                self._idb_counter += 1
                emit_record = dict(clean_payload)
                emit_record["kind"] = "mutation"
                emit_record["event_id"] = f"idbm-{self._idb_mutation_counter:06d}"
                emit_record["page_id"] = page_id
                emit_record["timestamp"] = ts
        if emit_record is not None:
            self._submit_stream_event("indexeddb", "indexeddb.jsonl", emit_record, required=False)

    def _capture_indexeddb(self, page, page_id: str, reason: str) -> None:
        if not getattr(self.cfg, "enable_indexeddb_capture", True):
            return
        if not self.running or not self.recorder.can_admit_new():
            return
        storage = getattr(self.recorder, "storage", None)
        max_bin = max(0, int(getattr(self.cfg, "max_idb_binary_bytes", 2 * 1024 * 1024)))
        max_total = max(0, int(getattr(self.cfg, "max_indexeddb_size", 25 * 1024 * 1024)))
        with self.recorder.lock:
            if storage is not None:
                self._sync_storage_session_refs(storage)
            remaining_total = max(0, max_total - self._idb_bytes_written)
        try:
            snap = page.evaluate(
                INDEXEDDB_SNAPSHOT_JS,
                {
                    "maxRecordsPerStore": 1000,
                    "maxBinaryBytes": max_bin,
                    "remainingTotalBytes": remaining_total,
                },
            )
        except Exception as exc:
            logger.debug("indexeddb snapshot failed for %s: %s", page_id, exc)
            return
        if not isinstance(snap, dict) or not snap.get("databases"):
            return
        if not self.recorder.can_admit_new():
            return
        snap_clean = dict(snap)
        binary_artifacts = snap_clean.pop("binary_artifacts", None)
        if not isinstance(binary_artifacts, list):
            binary_artifacts = []
        raw_bytes = json.dumps(snap_clean, ensure_ascii=False, default=str).encode("utf-8")
        db_summaries = [
            {
                "name": db.get("name"),
                "version": db.get("version"),
                "store_count": len(db.get("object_stores", [])),
                "truncated": bool(db.get("truncated", False)),
            }
            for db in snap_clean.get("databases", [])
        ]
        origin = snap_clean.get("origin", "")
        with self.recorder.lock:
            if storage is not None:
                self._sync_storage_session_refs(storage)
            self._idb_counter += 1
            idb_id = f"idb-{self._idb_counter:06d}"
            over_total = (self._idb_bytes_written + len(raw_bytes)) > max_total
            if not over_total:
                self._idb_bytes_written += len(raw_bytes)
        record = {
            "snapshot_id": idb_id,
            "page_id": page_id,
            "origin": origin,
            "reason": reason,
            "timestamp": datetime.datetime.now().isoformat(),
            "database_count": len(db_summaries),
            "databases": db_summaries,
            "size": len(raw_bytes),
            "truncated": bool(snap_clean.get("truncated", False)) or over_total,
            "truncation_reason": "max_indexeddb_size" if over_total else None,
            "artifact_path": None,
        }
        if over_total:
            self._submit_stream_event("indexeddb", "indexeddb.jsonl", record, required=False)
            return
        artifact_name = f"{idb_id}.json"
        self.recorder.submit_storage_task(
            WriteTask(
                kind="stream_artifact",
                payload=(
                    "indexeddb",
                    "indexeddb",
                    artifact_name,
                    raw_bytes,
                    "indexeddb.jsonl",
                    record,
                    "artifact_path",
                ),
                estimated_bytes=len(raw_bytes) + 256,
                required=False,
            )
        )

        max_b64_len = ((max_bin + 2) // 3) * 4
        for idx, item in enumerate(binary_artifacts):
            if not isinstance(item, dict):
                continue
            item_trunc = bool(item.get("truncated", False))
            trunc_reason = item.get("truncation_reason")
            if item.get("read_error") and not trunc_reason:
                trunc_reason = "read_error"
            b64_data = item.get("data_b64")
            bin_rec = {
                "kind": "binary_artifact",
                "snapshot_id": idb_id,
                "page_id": page_id,
                "origin": origin,
                "database": item.get("database"),
                "store": item.get("store"),
                "key_preview": item.get("key_preview"),
                "type": item.get("type"),
                "byte_length": item.get("byte_length"),
                "mime_type": item.get("mime_type"),
                "file_name": item.get("file_name"),
                "truncated": item_trunc,
                "truncation_reason": trunc_reason,
                "artifact_path": None,
            }
            if item_trunc or not b64_data:
                self._submit_stream_event("indexeddb", "indexeddb.jsonl", bin_rec, required=False)
                continue
            if not isinstance(b64_data, str):
                logger.debug("Non-string indexeddb data_b64 for %s", page_id)
                continue
            if len(b64_data) > max_b64_len:
                bin_rec["truncated"] = True
                bin_rec["truncation_reason"] = "max_idb_binary_bytes"
                self._submit_stream_event("indexeddb", "indexeddb.jsonl", bin_rec, required=False)
                continue
            try:
                raw_bin = base64.b64decode(b64_data, validate=True)
            except (binascii.Error, ValueError) as exc:
                logger.debug("Invalid base64 indexeddb binary for %s: %s", page_id, exc)
                continue
            bin_len = len(raw_bin)
            bin_rec["byte_length"] = bin_len
            if bin_len > max_bin:
                bin_rec["truncated"] = True
                bin_rec["truncation_reason"] = "max_idb_binary_bytes"
                self._submit_stream_event("indexeddb", "indexeddb.jsonl", bin_rec, required=False)
                continue
            with self.recorder.lock:
                over_bin_total = (self._idb_bytes_written + bin_len) > max_total
                if not over_bin_total:
                    self._idb_bytes_written += bin_len
            if over_bin_total:
                bin_rec["truncated"] = True
                bin_rec["truncation_reason"] = "max_indexeddb_size"
                self._submit_stream_event("indexeddb", "indexeddb.jsonl", bin_rec, required=False)
                continue
            bin_name = f"{idb_id}_bin_{idx:04d}.bin"
            self.recorder.submit_storage_task(
                WriteTask(
                    kind="stream_artifact",
                    payload=(
                        "indexeddb",
                        "indexeddb",
                        bin_name,
                        raw_bin,
                        "indexeddb.jsonl",
                        bin_rec,
                        "artifact_path",
                    ),
                    estimated_bytes=bin_len + 256,
                    required=False,
                )
            )

    def _capture_cache_storage(self, page, page_id: str, reason: str) -> None:
        if not getattr(self.cfg, "enable_cache_storage_capture", True):
            return
        if not self.running or not self.recorder.can_admit_new():
            return
        storage = getattr(self.recorder, "storage", None)
        capture_bodies = bool(getattr(self.cfg, "enable_cache_storage_bodies", True))
        max_entry = max(0, int(getattr(self.cfg, "max_cache_storage_body_size", 2 * 1024 * 1024)))
        max_total = max(0, int(getattr(self.cfg, "max_cache_storage_bytes", 25 * 1024 * 1024)))
        with self.recorder.lock:
            if storage is not None:
                self._sync_storage_session_refs(storage)
            remaining_total = max(0, max_total - self._cache_storage_bytes_written)
        try:
            snap = page.evaluate(
                CACHE_STORAGE_SNAPSHOT_JS,
                {
                    "maxCaches": 50,
                    "maxEntriesPerCache": 500,
                    "captureBodies": capture_bodies,
                    "maxBodyBytes": max_entry,
                    "remainingTotalBytes": remaining_total,
                },
            )
        except Exception as exc:
            logger.debug("cache_storage snapshot failed for %s: %s", page_id, exc)
            return
        if not isinstance(snap, dict) or not snap.get("entries"):
            return
        if not self.recorder.can_admit_new():
            return
        with self.recorder.lock:
            if storage is not None:
                self._sync_storage_session_refs(storage)
            self._cache_storage_counter += 1
            eid = f"cs-{self._cache_storage_counter:06d}"

        clean_entries = []
        pending_bodies = []
        for idx, raw_entry in enumerate(snap["entries"]):
            if not isinstance(raw_entry, dict):
                continue
            entry = dict(raw_entry)
            b64_data = entry.pop("body_b64", None)
            clean_entries.append(entry)
            if capture_bodies and not entry.get("opaque"):
                pending_bodies.append((idx, entry, b64_data))

        record = {
            "snapshot_id": eid,
            "page_id": page_id,
            "origin": snap.get("origin", ""),
            "reason": reason,
            "timestamp": datetime.datetime.now().isoformat(),
            "cache_count": snap.get("cache_count", 0),
            "entry_count": len(clean_entries),
            "entries": clean_entries,
            "truncated": bool(snap.get("truncated", False)),
        }
        # Emit summary row FIRST so existing consumers see cs_rows[0]["entries"][0].
        self._submit_stream_event("cache_storage", "cache_storage.jsonl", record, required=False)

        if not capture_bodies:
            return

        origin = snap.get("origin", "")
        max_b64_len = ((max_entry + 2) // 3) * 4
        for idx, entry, b64_data in pending_bodies:
            url = entry.get("url") or ""
            headers = entry.get("headers") if isinstance(entry.get("headers"), dict) else {}
            content_type = ""
            for hk, hv in headers.items():
                if isinstance(hk, str) and hk.lower() == "content-type":
                    content_type = str(hv or "")
                    break
            entry_truncated = bool(entry.get("body_truncated", False))
            trunc_reason = entry.get("truncation_reason")
            body_status = entry.get("body_status")
            entry_size = entry.get("body_size")
            if not isinstance(entry_size, int):
                entry_size = entry.get("content_length") if isinstance(entry.get("content_length"), int) else 0

            body_rec = {
                "kind": "body",
                "snapshot_id": eid,
                "page_id": page_id,
                "origin": origin,
                "cache_name": entry.get("cache_name", ""),
                "url": url,
                "method": entry.get("method", "GET"),
                "status": entry.get("status"),
                "content_type": content_type,
                "size": entry_size,
                "opaque": False,
                "truncated": False,
                "truncation_reason": None,
                "body_path": None,
            }

            if entry_truncated or (not b64_data and (trunc_reason or body_status == "READ_ERROR")):
                body_rec["truncated"] = entry_truncated
                body_rec["truncation_reason"] = trunc_reason
                self._submit_stream_event("cache_storage", "cache_storage.jsonl", body_rec, required=False)
                continue

            if not b64_data:
                continue

            if not isinstance(b64_data, str):
                logger.debug("Non-string cache_storage body_b64 for %s (%s)", page_id, url)
                continue

            if len(b64_data) > max_b64_len:
                body_rec["truncated"] = True
                body_rec["truncation_reason"] = "max_cache_storage_body_size"
                self._submit_stream_event("cache_storage", "cache_storage.jsonl", body_rec, required=False)
                continue

            try:
                raw_bytes = base64.b64decode(b64_data, validate=True)
            except (binascii.Error, ValueError) as exc:
                logger.debug("Invalid base64 cache_storage body for %s (%s): %s", page_id, url, exc)
                continue

            body_len = len(raw_bytes)
            body_rec["size"] = body_len
            if body_len > max_entry:
                body_rec["truncated"] = True
                body_rec["truncation_reason"] = "max_cache_storage_body_size"
                self._submit_stream_event("cache_storage", "cache_storage.jsonl", body_rec, required=False)
                continue

            with self.recorder.lock:
                over_cs_total = (self._cache_storage_bytes_written + body_len) > max_total
                if not over_cs_total:
                    self._cache_storage_bytes_written += body_len
            if over_cs_total:
                body_rec["truncated"] = True
                body_rec["truncation_reason"] = "max_cache_storage_bytes"
                self._submit_stream_event("cache_storage", "cache_storage.jsonl", body_rec, required=False)
                continue

            ext = _sanitize_extension(determine_extension(url, content_type, "")) or ".bin"
            artifact_name = f"{eid}_{idx:04d}{ext}"
            self.recorder.submit_storage_task(
                WriteTask(
                    kind="stream_artifact",
                    payload=(
                        "cache_storage",
                        "cache_storage_bodies",
                        artifact_name,
                        raw_bytes,
                        "cache_storage.jsonl",
                        body_rec,
                        "body_path",
                    ),
                    estimated_bytes=body_len + 256,
                    required=False,
                )
            )

    def _capture_screenshot(self, page, page_id: str, reason: str) -> None:
        if not self.running or not self.recorder.can_admit_new():
            return
        mode = str(getattr(self.cfg, "screenshot_mode", "off") or "off").lower()
        if mode == "off" or mode not in _VALID_SCREENSHOT_MODES:
            return
        storage = getattr(self.recorder, "storage", None)
        if storage is None:
            return
        self._sync_storage_session_refs(storage)
        try:
            if page is None or (callable(getattr(page, "is_closed", None)) and page.is_closed()):
                return
            url = getattr(page, "url", "") or ""
        except Exception:
            return
        if not self._is_storage_capturable_url(url):
            return

        max_count = int(getattr(self.cfg, "max_screenshots", 100))
        max_bytes = int(getattr(self.cfg, "max_screenshot_bytes", 50 * 1024 * 1024))
        import datetime
        if self._ss_counter >= max_count or self._ss_bytes_written >= max_bytes:
            if not self._ss_truncated_logged:
                self._ss_truncated_logged = True
                self._submit_stream_event(
                    "screenshots",
                    "screenshots.jsonl",
                    {
                        "screenshot_id": f"ss-cap-{self._ss_counter:06d}",
                        "page_id": page_id,
                        "url": url,
                        "reason": reason,
                        "timestamp": datetime.datetime.now().isoformat(),
                        "truncated": True,
                        "truncation_reason": "max_screenshots" if self._ss_counter >= max_count else "max_screenshot_bytes",
                        "file_path": None,
                    },
                    required=False,
                )
            return

        fmt = str(getattr(self.cfg, "screenshot_format", "jpeg") or "jpeg").lower()
        if fmt not in ("jpeg", "png"):
            fmt = "jpeg"
        ext = "jpg" if fmt == "jpeg" else "png"
        kwargs = {"type": fmt, "full_page": False, "timeout": 5000}
        if fmt == "jpeg":
            kwargs["quality"] = 80
        try:
            raw_bytes = page.screenshot(**kwargs)
        except Exception as exc:
            logger.debug("screenshot failed for %s: %s", page_id, exc)
            return
        if not raw_bytes or not self.recorder.can_admit_new():
            return
        if (self._ss_bytes_written + len(raw_bytes)) > max_bytes:
            if not self._ss_truncated_logged:
                self._ss_truncated_logged = True
                self._submit_stream_event(
                    "screenshots",
                    "screenshots.jsonl",
                    {
                        "screenshot_id": f"ss-cap-{self._ss_counter:06d}",
                        "page_id": page_id,
                        "url": url,
                        "reason": reason,
                        "timestamp": datetime.datetime.now().isoformat(),
                        "truncated": True,
                        "truncation_reason": "max_screenshot_bytes",
                        "file_path": None,
                    },
                    required=False,
                )
            return

        self._ss_counter += 1
        self._ss_bytes_written += len(raw_bytes)
        ss_id = f"ss-{self._ss_counter:06d}"
        artifact_name = f"{ss_id}.{ext}"
        record = {
            "screenshot_id": ss_id,
            "page_id": page_id,
            "url": url,
            "reason": reason,
            "format": fmt,
            "size": len(raw_bytes),
            "timestamp": datetime.datetime.now().isoformat(),
            "truncated": False,
            "file_path": None,
        }
        self.recorder.submit_storage_task(
            WriteTask(
                kind="stream_artifact",
                payload=(
                    "screenshots",
                    "screenshots",
                    artifact_name,
                    raw_bytes,
                    "screenshots.jsonl",
                    record,
                    "file_path",
                ),
                estimated_bytes=len(raw_bytes) + 256,
                required=False,
            )
        )

    def _start_screencast_on_page(self, page_id: str, cdp) -> None:
        if not self.running or not self.recorder.can_admit_new():
            return
        if not getattr(self.cfg, "enable_screencast", False) or not getattr(self.cfg, "enable_cdp", True):
            return
        storage = getattr(self.recorder, "storage", None)
        if storage is not None:
            self._sync_storage_session_refs(storage)
        with self._screencast_lock:
            if self._screencast_capped or page_id in self._screencast_active_pages:
                return
        fmt = str(getattr(self.cfg, "screencast_format", "jpeg") or "jpeg").lower()
        if fmt not in ("jpeg", "png"):
            fmt = "jpeg"
        every_nth = max(1, int(getattr(self.cfg, "screencast_every_nth_frame", 2)))
        params = {"format": fmt, "everyNthFrame": every_nth}
        if fmt == "jpeg":
            params["quality"] = max(0, min(100, int(getattr(self.cfg, "screencast_quality", 70))))
        try:
            cdp.on(
                "Page.screencastFrame",
                lambda event, _pid=page_id, _cdp=cdp: self._on_cdp_screencast_frame(_pid, _cdp, event),
            )
            cdp.send("Page.startScreencast", params)
            with self._screencast_lock:
                self._screencast_active_pages.add(page_id)
        except Exception as exc:
            logger.debug("Page.startScreencast failed for %s: %s", page_id, exc)

    def _stop_screencast_on_page(self, page_id: str) -> None:
        with self._screencast_lock:
            if page_id not in self._screencast_active_pages:
                return
            self._screencast_active_pages.discard(page_id)
        cdp = self.cdp_sessions.get(page_id)
        if cdp is None:
            return
        try:
            cdp.send("Page.stopScreencast")
        except Exception as exc:
            logger.debug("Page.stopScreencast failed for %s: %s", page_id, exc)

    def _stop_all_screencasts(self) -> None:
        with self._screencast_lock:
            page_ids = list(self._screencast_active_pages)
        for pid in page_ids:
            self._stop_screencast_on_page(pid)

    def _handle_screencast_cap(self, page_id: str, reason: str, metadata: dict, session_id) -> None:
        with self._screencast_lock:
            self._screencast_capped = True
            if self._screencast_truncated_logged:
                should_log = False
            else:
                self._screencast_truncated_logged = True
                should_log = True
            cap_seq = self._screencast_counter
        self._stop_all_screencasts()
        if not should_log:
            return
        fmt = str(getattr(self.cfg, "screencast_format", "jpeg") or "jpeg").lower()
        if fmt not in ("jpeg", "png"):
            fmt = "jpeg"
        marker_record = {
            "frame_id": f"sc-cap-{cap_seq:06d}",
            "page_id": page_id,
            "timestamp": datetime.datetime.now().isoformat(),
            "cdp_timestamp": metadata.get("timestamp"),
            "session_id": session_id,
            "width": metadata.get("deviceWidth"),
            "height": metadata.get("deviceHeight"),
            "format": fmt,
            "size": 0,
            "file_path": None,
            "truncated": True,
            "truncation_reason": reason,
        }
        self._submit_stream_event("screencast", "screencast.jsonl", marker_record, required=False)

    def _on_cdp_screencast_frame(self, page_id: str, cdp, event: dict) -> None:
        # Always acknowledge immediately before any running/cap/decode/enqueue work
        # so Chromium's compositor never stalls.
        session_id = event.get("sessionId") if isinstance(event, dict) else None
        if session_id is not None:
            try:
                cdp.send("Page.screencastFrameAck", {"sessionId": session_id})
            except Exception as exc:
                logger.debug("Page.screencastFrameAck failed for %s: %s", page_id, exc)
        if not isinstance(event, dict) or not self.running or not self.recorder.can_admit_new():
            return
        storage = getattr(self.recorder, "storage", None)
        if storage is None:
            return
        self._sync_storage_session_refs(storage)
        if self._screencast_capped:
            return

        metadata = event.get("metadata") if isinstance(event.get("metadata"), dict) else {}
        max_frames = int(getattr(self.cfg, "max_screencast_frames", 500))
        max_bytes = int(getattr(self.cfg, "max_screencast_bytes", 100 * 1024 * 1024))

        cap_reason = None
        with self._screencast_lock:
            if self._screencast_capped:
                return
            if self._screencast_counter >= max_frames:
                cap_reason = "max_screencast_frames"
            elif self._screencast_bytes_written >= max_bytes:
                cap_reason = "max_screencast_bytes"
        if cap_reason is not None:
            self._handle_screencast_cap(page_id, cap_reason, metadata, session_id)
            return

        b64_data = event.get("data")
        if not isinstance(b64_data, str) or not b64_data:
            logger.debug("Empty/non-string screencast frame data for %s", page_id)
            return
        try:
            raw_bytes = base64.b64decode(b64_data, validate=True)
        except (binascii.Error, ValueError) as exc:
            logger.debug("Invalid base64 screencast frame for %s: %s", page_id, exc)
            return
        if not raw_bytes:
            return

        cap_reason = None
        with self._screencast_lock:
            if self._screencast_capped:
                return
            if self._screencast_counter >= max_frames:
                cap_reason = "max_screencast_frames"
            elif (self._screencast_bytes_written + len(raw_bytes)) > max_bytes:
                cap_reason = "max_screencast_bytes"
            else:
                self._screencast_counter += 1
                self._screencast_bytes_written += len(raw_bytes)
                seq = self._screencast_counter
        if cap_reason is not None:
            self._handle_screencast_cap(page_id, cap_reason, metadata, session_id)
            return

        fmt = str(getattr(self.cfg, "screencast_format", "jpeg") or "jpeg").lower()
        if fmt not in ("jpeg", "png"):
            fmt = "jpeg"
        ext = "jpg" if fmt == "jpeg" else "png"
        safe_pid = sanitize_filename_component(str(page_id)) or "page"
        artifact_name = f"{safe_pid}_{seq:06d}.{ext}"
        record = {
            "frame_id": f"sc-{seq:06d}",
            "page_id": page_id,
            "timestamp": datetime.datetime.now().isoformat(),
            "cdp_timestamp": metadata.get("timestamp"),
            "session_id": session_id,
            "width": metadata.get("deviceWidth"),
            "height": metadata.get("deviceHeight"),
            "format": fmt,
            "size": len(raw_bytes),
            "file_path": None,
            "truncated": False,
        }
        self.recorder.submit_storage_task(
            WriteTask(
                kind="stream_artifact",
                payload=(
                    "screencast",
                    "screencast",
                    artifact_name,
                    raw_bytes,
                    "screencast.jsonl",
                    record,
                    "file_path",
                ),
                estimated_bytes=len(raw_bytes) + 256,
                required=False,
            )
        )

    def _submit_timing_entries(
        self, page_id: str, origin: str, reason: str, entries: list, truncated: bool
    ) -> int:
        if not isinstance(entries, list) or not entries:
            return 0
        safe_origin = _clamp_binding_str(origin, _MAX_TIMING_ORIGIN_LEN)
        safe_reason = _clamp_binding_str(reason, _MAX_TIMING_REASON_LEN, default="unknown")
        is_truncated = bool(truncated)
        candidates = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            et = entry.get("entryType")
            if not isinstance(et, str):
                continue
            clean = {k: entry[k] for k in _ALLOWED_TIMING_ENTRY_FIELDS if k in entry}
            entry_bytes = _json_utf8_len(clean)
            if entry_bytes > _MAX_TIMING_ENTRY_JSON_BYTES:
                is_truncated = True
                if "detail" in clean:
                    clean["detail"] = {"__truncated": True, "reason": "max_timing_entry_bytes"}
                    entry_bytes = _json_utf8_len(clean)
                if entry_bytes > _MAX_TIMING_ENTRY_JSON_BYTES:
                    continue
            key = (
                et,
                _hashable_timing_scalar(clean.get("name")),
                _hashable_timing_scalar(clean.get("startTime")),
                _hashable_timing_scalar(clean.get("duration")),
                _hashable_timing_scalar(clean.get("value")),
                _hashable_timing_scalar(clean.get("hadRecentInput")),
            )
            candidates.append((key, clean, entry_bytes))
        if not candidates:
            return 0
        storage = getattr(self.recorder, "storage", None)
        new_entries = []
        batch_bytes = 0
        with self.recorder.lock:
            if storage is not None:
                self._sync_storage_session_refs(storage)
            seen = self._seen_timing_keys.setdefault(page_id, set())
            for key, clean, entry_bytes in candidates:
                if key in seen:
                    continue
                if batch_bytes + entry_bytes > _MAX_TIMING_BATCH_JSON_BYTES:
                    is_truncated = True
                    break
                seen.add(key)
                new_entries.append(clean)
                batch_bytes += entry_bytes
            if not new_entries:
                return 0
            self._timing_counter += 1
            tid = f"tm-{self._timing_counter:06d}"
        self._submit_stream_event(
            "timing",
            "timing.jsonl",
            {
                "snapshot_id": tid,
                "page_id": page_id,
                "origin": safe_origin,
                "reason": safe_reason,
                "timestamp": datetime.datetime.now().isoformat(),
                "entry_count": len(new_entries),
                "entries": new_entries,
                "truncated": is_truncated,
            },
            required=False,
        )
        return len(new_entries)

    def _on_timing_vitals(self, source, payload) -> None:
        if not self.running or not self.recorder.can_admit_new():
            return
        if self.browser_mode == "main_chrome_cdp":
            return
        if not getattr(self.cfg, "enable_timing_capture", True):
            return
        if not isinstance(payload, dict):
            return
        raw_entries = payload.get("entries")
        if not isinstance(raw_entries, list) or not raw_entries:
            return
        page = source.get("page") if isinstance(source, dict) else None
        page_id = getattr(page, "_page_id", "unknown") if page is not None else "unknown"
        truncated = bool(payload.get("truncated", False))
        entries = raw_entries
        if len(entries) > _MAX_TIMING_ENTRIES:
            entries = entries[:_MAX_TIMING_ENTRIES]
            truncated = True
        self._submit_timing_entries(
            page_id,
            _clamp_binding_str(payload.get("origin"), _MAX_TIMING_ORIGIN_LEN),
            _clamp_binding_str(payload.get("reason"), _MAX_TIMING_REASON_LEN, default="unload"),
            entries,
            truncated,
        )

    def _capture_timing_snapshot(self, page, page_id: str, reason: str) -> None:
        if not getattr(self.cfg, "enable_timing_capture", True):
            return
        if not self.running or not self.recorder.can_admit_new():
            return
        storage = getattr(self.recorder, "storage", None)
        if storage is not None:
            self._sync_storage_session_refs(storage)
        try:
            if page is None or (callable(getattr(page, "is_closed", None)) and page.is_closed()):
                return
            url = getattr(page, "url", "") or ""
        except Exception:
            return
        if not self._is_storage_capturable_url(url):
            return
        try:
            snap = page.evaluate(TIMING_SNAPSHOT_JS, {"maxEntries": _MAX_TIMING_ENTRIES})
        except Exception as exc:
            logger.debug("timing snapshot failed for %s: %s", page_id, exc)
            return
        if not isinstance(snap, dict) or not snap.get("entries"):
            return
        self._submit_timing_entries(
            page_id,
            snap.get("origin", ""),
            reason,
            snap["entries"],
            bool(snap.get("truncated", False)),
        )

    def _capture_env_metadata(self, page) -> None:
        if not getattr(self.cfg, "enable_env_metadata", True) or self._env_captured:
            return
        storage = getattr(self.recorder, "storage", None)
        if storage is None or not hasattr(storage, "set_environment"):
            return
        self._sync_storage_session_refs(storage)
        try:
            if page is None or (callable(getattr(page, "is_closed", None)) and page.is_closed()):
                return
            url = getattr(page, "url", "") or ""
        except Exception:
            return
        if not self._is_storage_capturable_url(url):
            return
        try:
            env = page.evaluate(ENV_METADATA_JS)
        except Exception as exc:
            logger.debug("env metadata capture failed: %s", exc)
            return
        if isinstance(env, dict):
            storage.set_environment(env)
            self._env_captured = True

    def _collect_page_storage_now(self, page, page_id: str, reason: str) -> None:
        if not self.running or not self.recorder.can_admit_new():
            return
        try:
            if page is None or (callable(getattr(page, "is_closed", None)) and page.is_closed()):
                return
            url = getattr(page, "url", "") or ""
        except Exception:
            return
        if not self._is_storage_capturable_url(url):
            return
        self._capture_web_storage_snapshot(page, page_id, reason)
        self._capture_indexeddb(page, page_id, reason)
        self._capture_cache_storage(page, page_id, reason)

    def _submit_stream_event(self, stream_name: str, filename: str, record: dict, *, required: bool) -> None:
        try:
            est_bytes = max(
                256,
                len(json.dumps(record, ensure_ascii=False, default=str).encode("utf-8")),
            )
        except Exception:
            est_bytes = 512
        self.recorder.submit_storage_task(
            WriteTask(
                kind="stream_jsonl",
                payload=(stream_name, filename, record),
                estimated_bytes=est_bytes,
                required=required,
            )
        )

    def _on_console_message(self, page_id: str, msg) -> None:
        if not self.running or not self.recorder.can_admit_new():
            return
        if not getattr(self.cfg, "enable_console_capture", True):
            return
        try:
            import datetime
            raw_text = getattr(msg, "text", "") or ""
            text, text_trunc = _truncate_str(raw_text, _MAX_CONSOLE_TEXT_LEN)
            truncated = text_trunc
            raw_args = list(getattr(msg, "args", None) or [])
            if len(raw_args) > _MAX_CONSOLE_ARGS:
                truncated = True
                raw_args = raw_args[:_MAX_CONSOLE_ARGS]
            serialized_args = []
            for arg in raw_args:
                if not self.running or not self.recorder.can_admit_new():
                    return
                val, arg_trunc = _serialize_console_arg(arg, _MAX_CONSOLE_ARG_LEN)
                serialized_args.append(val)
                if arg_trunc:
                    truncated = True
            loc = getattr(msg, "location", None) or {}
            location = {
                "url": loc.get("url", ""),
                "lineNumber": loc.get("lineNumber"),
                "columnNumber": loc.get("columnNumber"),
            } if isinstance(loc, dict) else {}
            with self.recorder.lock:
                self._console_counter += 1
                event_id = f"con-{self._console_counter:06d}"
            record = {
                "event_id": event_id,
                "kind": "console",
                "page_id": page_id,
                "timestamp": datetime.datetime.now().isoformat(),
                "type": getattr(msg, "type", "log") or "log",
                "text": text,
                "args": serialized_args,
                "location": location,
                "truncated": truncated,
            }
            self._submit_stream_event("console", "console.jsonl", record, required=False)
        except Exception as exc:
            logger.debug("console capture failed for %s: %s", page_id, exc)

    def _on_page_error(self, page_id: str, error) -> None:
        if not self.running or not self.recorder.can_admit_new():
            return
        if not getattr(self.cfg, "enable_console_capture", True):
            return
        try:
            import datetime
            raw_name = getattr(error, "name", None) or type(error).__name__
            raw_msg = getattr(error, "message", None)
            if raw_msg is None:
                raw_msg = str(error)
            raw_stack = getattr(error, "stack", None) or ""
            msg, msg_trunc = _truncate_str(raw_msg, _MAX_CONSOLE_TEXT_LEN)
            stack, stack_trunc = _truncate_str(raw_stack, _MAX_CONSOLE_STACK_LEN)
            with self.recorder.lock:
                self._console_counter += 1
                event_id = f"err-{self._console_counter:06d}"
            record = {
                "event_id": event_id,
                "kind": "pageerror",
                "page_id": page_id,
                "timestamp": datetime.datetime.now().isoformat(),
                "name": str(raw_name),
                "message": msg,
                "stack": stack,
                "truncated": msg_trunc or stack_trunc,
            }
            self._submit_stream_event("console", "console.jsonl", record, required=False)
        except Exception as exc:
            logger.debug("pageerror capture failed for %s: %s", page_id, exc)

    def _on_page_crash(self, page_id: str, page) -> None:
        url = ""
        try:
            url = getattr(page, "url", "") or ""
        except Exception:
            url = ""
        logger.warning("Renderer crash detected on %s (%s)", page_id, url)
        if not self.recorder.can_admit_new():
            return
        import datetime
        with self.recorder.lock:
            self._console_counter += 1
            event_id = f"crash-{self._console_counter:06d}"
        record = {
            "event_id": event_id,
            "kind": "crash",
            "page_id": page_id,
            "timestamp": datetime.datetime.now().isoformat(),
            "url": url,
            "message": "Renderer process crashed",
        }
        self._submit_stream_event("console", "console.jsonl", record, required=True)

    def _on_playwright_dialog(self, page_id: str, dialog) -> None:
        dialog_type = str(getattr(dialog, "type", "alert") or "alert").lower()
        message = str(getattr(dialog, "message", "") or "")
        default_prompt = getattr(dialog, "default_value", None)
        policy = self._resolve_dialog_policy()
        should_accept = False
        if policy == "accept":
            should_accept = True
        elif policy == "dismiss":
            should_accept = False
        else:  # auto_safe
            should_accept = dialog_type in ("alert", "beforeunload")
        action = "accepted" if should_accept else "dismissed"
        user_input = default_prompt if (should_accept and dialog_type == "prompt") else None
        try:
            if should_accept:
                dialog.accept()
            else:
                dialog.dismiss()
        except Exception as exc:
            logger.debug("Dialog %s handling failed for %s: %s", dialog_type, page_id, exc)
            action = "error"
        if not self.running or not self.recorder.can_admit_new():
            return
        if not getattr(self.cfg, "enable_dialog_capture", True):
            return
        import datetime
        with self.recorder.lock:
            self._dialog_counter += 1
            dialog_id = f"dlg-{self._dialog_counter:06d}"
        record = {
            "dialog_id": dialog_id,
            "page_id": page_id,
            "timestamp": datetime.datetime.now().isoformat(),
            "type": dialog_type,
            "message": message,
            "default_prompt": default_prompt,
            "action": action,
            "user_input": user_input,
            "source": "playwright",
        }
        self._submit_stream_event("dialogs", "dialogs.jsonl", record, required=True)

    def _on_cdp_dialog_opening(self, page_id: str, event: dict) -> None:
        if not self.running or not self.recorder.can_admit_new():
            return
        if not getattr(self.cfg, "enable_dialog_capture", True):
            return
        import datetime
        with self.recorder.lock:
            self._dialog_counter += 1
            dialog_id = f"dlg-{self._dialog_counter:06d}"
        self._pending_dialogs[page_id] = {
            "dialog_id": dialog_id,
            "page_id": page_id,
            "timestamp": datetime.datetime.now().isoformat(),
            "type": str(event.get("type", "alert") or "alert").lower(),
            "message": str(event.get("message", "") or ""),
            "default_prompt": event.get("defaultPrompt"),
            "url": event.get("url", ""),
            "source": "cdp_observe",
        }

    def _on_cdp_dialog_closed(self, page_id: str, event: dict) -> None:
        pending = self._pending_dialogs.pop(page_id, None)
        if pending is None:
            return
        if not self.recorder.can_admit_new():
            return
        pending["action"] = "accepted" if event.get("result") else "dismissed"
        pending["user_input"] = event.get("userInput")
        self._submit_stream_event("dialogs", "dialogs.jsonl", pending, required=True)

    def _flush_pending_dialog(self, page_id: str, action: str = "unknown_open_at_close") -> None:
        pending = self._pending_dialogs.pop(page_id, None)
        if pending is None:
            return
        if not self.recorder.can_admit_new():
            return
        pending["action"] = action
        pending["user_input"] = None
        self._submit_stream_event("dialogs", "dialogs.jsonl", pending, required=True)

    def _on_page_close(self, page_id):
        self._flush_pending_dialog(page_id, action="unknown_open_at_close")
        storage = getattr(self.recorder, "storage", None)
        if storage is not None and hasattr(storage, "mark_page_closed"):
            try:
                storage.mark_page_closed(page_id)
            except Exception:
                pass
        self._page_openers.pop(page_id, None)
        # Runs strictly on the Playwright thread — safe to cancel active downloads here.
        active_dls = self._active_downloads.pop(page_id, set())
        for dl in list(active_dls):
            try:
                dl.cancel()
            except Exception as e:
                logger.debug(f"Error cancelling active download on close for {page_id}: {e}")
        self.pages_by_id.pop(page_id, None)
        frame_ids = self._page_frame_ids.pop(page_id, set())
        for fid in frame_ids:
            self._purge_frame_state(fid)
        if page_id in self.cdp_sessions:
            try:
                self._stop_screencast_on_page(page_id)
                self._worker_cdp.detach_page(page_id)
                # Playwright automatically detaches CDP on page close, 
                # we just need to clean up our reference.
                del self.cdp_sessions[page_id]
            except Exception as e:
                logger.error(f"Error cleaning up CDP session for {page_id}: {e}")
        try:
            self.recorder.handle_page_close(page_id)
        except Exception as e:
            logger.error(f"Error handling page close in recorder for {page_id}: {e}")

    def capture_frame_dom(self, frame, page_id, reason, nav_frame_id=None, dom_snapshot_id=None):
        if not self.running or not self.recorder.can_admit_new():
            return
        if not self.cfg.enable_dom_snapshots:
            return
        try:
            if callable(getattr(frame, "is_detached", None)) and frame.is_detached():
                return
        except Exception:
            return
        try:
            pg = getattr(frame, "page", None)
            if pg is not None and callable(getattr(pg, "is_closed", None)) and pg.is_closed():
                return
        except Exception:
            return
        frame_url = getattr(frame, "url", "") or ""
        if frame_url.startswith(("chrome://", "chrome-extension://", "devtools://", "edge://")):
            return
        try:
            # Execute the serializer closure directly instead of trusting a
            # page-mutable global window.__recorder_serializeDOM property.
            eval_start = time.monotonic()
            html = frame.evaluate(DOM_SERIALIZER_JS)
            eval_elapsed = time.monotonic() - eval_start
            if eval_elapsed >= 2.0:
                logger.warning(
                    "Slow DOM capture for %s (%s) took %.2fs",
                    page_id,
                    frame_url,
                    eval_elapsed,
                )
            # Re-check lifecycle/page/frame after evaluate() yields so closing/detaching
            # during JS evaluation cannot re-populate purged frame maps.
            if not self.running or not self.recorder.can_admit_new():
                return
            if page_id not in self.pages_by_id:
                return
            try:
                if callable(getattr(frame, "is_detached", None)) and frame.is_detached():
                    return
            except Exception:
                return
            if html:
                html_bytes = html.encode('utf-8')
                import datetime
                from models import DOMSnapshotRecord
                
                # Determine canonical frame id
                
                f_id = self.recorder.frame_registry.get_cdp_frame_id(frame) or "unknown"
                
                # Use predefined dom_snapshot_id if this is the exact frame that navigated;
                # otherwise allocate deterministically in memory (zero disk I/O).
                assigned_id = ""
                if nav_frame_id and dom_snapshot_id and f_id == nav_frame_id:
                    assigned_id = dom_snapshot_id
                elif self.recorder.storage is not None:
                    assigned_id = self.recorder.storage.get_next_dom_snapshot_id(page_id, f_id)

                record = DOMSnapshotRecord(
                    snapshot_id=assigned_id,
                    page_id=page_id,
                    frame_id=f_id,
                    url=frame.url,
                    timestamp=datetime.datetime.now().isoformat(),
                    reason=reason,
                    title=frame.page.title() if frame == frame.page.main_frame else "",
                    html_path="",
                    html_sha256="",
                    html_size=0
                )
                self.recorder.submit_storage_task(
                    WriteTask(
                        kind="dom_snapshot",
                        payload=(record, html_bytes),
                        estimated_bytes=len(html_bytes),
                        required=True,
                    )
                )
                self.latest_dom_id[f_id] = record.snapshot_id
                self._track_frame_id(page_id, f_id)
        except Exception as e:
            logger.error(f"DOM capture failed for {page_id}: {e}")

    def capture_all_frames(self, page, page_id, reason, nav_frame_id=None, dom_snapshot_id=None):
        if not self.running or not self.recorder.can_admit_new():
            return
        if not self.cfg.enable_dom_snapshots:
            return
        try:
            if callable(getattr(page, "is_closed", None)) and page.is_closed():
                return
            for frame in page.frames:
                if not self.running or not self.recorder.can_admit_new():
                    return
                self.capture_frame_dom(frame, page_id, reason, nav_frame_id=nav_frame_id, dom_snapshot_id=dom_snapshot_id)
        except Exception as e:
            logger.error(f"Failed to capture all frames for {page_id}: {e}")

    def _on_cdp_request(self, event, page_id):
        req = event.get("request", {})
        url = req.get("url")
        method = req.get("method")
        initiator = event.get("initiator")
        request_id = event.get("requestId")
        if url and request_id:
            self.recorder.attach_cdp_request(url, method, request_id, initiator or {}, event, page_id)
            try:
                rec = self.recorder.pending_cdp.get(request_id)
                if rec is not None and rec.sequence is not None:
                    if len(self._cdp_req_sequences) > 10000:
                        self._cdp_req_sequences.clear()
                    self._cdp_req_sequences[request_id] = rec.sequence
            except Exception:
                pass

    def _on_cdp_sse_message(self, page_id: str, event: dict) -> None:
        if not self.running or not self.recorder.can_admit_new():
            return
        if not getattr(self.cfg, "enable_sse_capture", True):
            return
        if not isinstance(event, dict):
            return
        import datetime
        request_id = event.get("requestId")
        txn_seq = self._cdp_req_sequences.get(request_id) if request_id else None
        if txn_seq is None and request_id:
            try:
                rec = self.recorder.pending_cdp.get(request_id)
                if rec is not None:
                    txn_seq = rec.sequence
            except Exception:
                txn_seq = None
        data, truncated = _truncate_str(event.get("data", ""), _MAX_SSE_DATA_LEN)
        with self.recorder.lock:
            self._sse_counter += 1
            eid = f"sse-{self._sse_counter:06d}"
        record = {
            "event_id": eid,
            "page_id": page_id,
            "timestamp": datetime.datetime.now().isoformat(),
            "request_id": request_id,
            "transaction_sequence": txn_seq,
            "event_name": event.get("eventName"),
            "sse_event_id": event.get("eventId"),
            "data": data,
            "truncated": truncated,
            "cdp_timestamp": event.get("timestamp"),
        }
        self._submit_stream_event("sse", "sse.jsonl", record, required=False)

    def _on_worker_cdp_degraded(self, info: dict) -> None:
        storage = self._worker_storage_ref or getattr(self.recorder, "storage", None)
        if storage is not None and hasattr(storage, "set_capabilities"):
            try:
                storage.set_capabilities({"workers": "lifecycle_only"})
            except Exception as exc:
                logger.debug("Failed to downgrade workers capability: %s", exc)

    def _emit_worker_event(self, page_id: str, fields: dict) -> None:
        if not self.recorder.can_admit_new():
            return
        if not getattr(self.cfg, "enable_worker_capture", True):
            return
        import datetime
        with self.recorder.lock:
            self._worker_counter += 1
            wid = f"wrk-{self._worker_counter:06d}"
        record = dict(fields)
        record["event_id"] = wid
        record["page_id"] = page_id
        record["timestamp"] = datetime.datetime.now().isoformat()
        self._submit_stream_event("workers", "workers.jsonl", record, required=False)

    def _on_worker_attached(self, page_id: str, worker) -> None:
        if not self.running or not self.recorder.can_admit_new():
            return
        url = ""
        try:
            url = getattr(worker, "url", "") or ""
        except Exception:
            url = ""
        self._emit_worker_event(
            page_id,
            {
                "kind": "lifecycle",
                "event": "created",
                "target_type": "worker",
                "url": url,
                "source": "playwright",
            },
        )
        try:
            worker.on(
                "close",
                lambda w: self._emit_worker_event(
                    page_id,
                    {
                        "kind": "lifecycle",
                        "event": "closed",
                        "target_type": "worker",
                        "url": getattr(w, "url", url) or url,
                        "source": "playwright",
                    },
                ),
            )
        except Exception:
            pass

    def _on_cdp_target_attached(self, page_id: str, event: dict) -> None:
        if not self.running or not self.recorder.can_admit_new():
            return
        if not isinstance(event, dict):
            return
        tinfo = event.get("targetInfo") or {}
        ttype = str(tinfo.get("type", "") or "").lower()
        if ttype not in _WORKER_TARGET_TYPES:
            return
        session_id = event.get("sessionId")
        if session_id:
            self._attached_worker_sessions.add(session_id)
        self._emit_worker_event(
            page_id,
            {
                "kind": "lifecycle",
                "event": "attached",
                "worker_id": tinfo.get("targetId") or session_id,
                "target_type": ttype,
                "target_id": tinfo.get("targetId"),
                "session_id": session_id,
                "url": tinfo.get("url", ""),
                "source": "cdp_target",
            },
        )

    def _on_cdp_target_detached(self, page_id: str, event: dict) -> None:
        if not self.recorder.can_admit_new():
            return
        if not isinstance(event, dict):
            return
        session_id = event.get("sessionId")
        if not session_id or session_id not in self._attached_worker_sessions:
            return
        self._attached_worker_sessions.discard(session_id)
        self._emit_worker_event(
            page_id,
            {
                "kind": "lifecycle",
                "event": "detached",
                "worker_id": event.get("targetId") or session_id,
                "target_id": event.get("targetId"),
                "session_id": session_id,
                "source": "cdp_target",
            },
        )

    def _on_messaging_event(self, source, payload) -> None:
        if not self.running or not self.recorder.can_admit_new():
            return
        if not getattr(self.cfg, "enable_messaging_capture", True):
            return
        if not isinstance(payload, dict):
            return
        page = source.get("page") if isinstance(source, dict) else None
        page_id = getattr(page, "_page_id", "unknown") if page is not None else "unknown"
        import datetime
        with self.recorder.lock:
            self._messaging_counter += 1
            mid = f"msg-{self._messaging_counter:06d}"
        record = dict(payload)
        record["event_id"] = mid
        record["page_id"] = page_id
        record["timestamp"] = datetime.datetime.now().isoformat()
        self._submit_stream_event("messaging", "messaging.jsonl", record, required=False)

    def _on_webrtc_event(self, source, payload) -> None:
        if not self.running or not self.recorder.can_admit_new():
            return
        if not getattr(self.cfg, "enable_webrtc_capture", True):
            return
        if not isinstance(payload, dict):
            return
        page = source.get("page") if isinstance(source, dict) else None
        page_id = getattr(page, "_page_id", "unknown") if page is not None else "unknown"
        import datetime
        with self.recorder.lock:
            self._webrtc_counter += 1
            wid = f"rtc-{self._webrtc_counter:06d}"
        record = dict(payload)
        record["event_id"] = wid
        record["page_id"] = page_id
        record["timestamp"] = datetime.datetime.now().isoformat()
        self._submit_stream_event("webrtc", "webrtc.jsonl", record, required=False)

    def trigger_dom_snapshot(self):
        self._enqueue_command({"action": "capture_dom"}, critical=False)

    def stop(self):
        # Do NOT call download.cancel() here: stop() is invoked off the Playwright
        # thread and Playwright Download objects are greenlet-bound to that thread.
        self.running = False
        pure_cdp = self._pure_cdp
        if pure_cdp is not None:
            pure_cdp.stop()

    def _resolve_cdp_staging_path(
        self,
        guid: object,
        staging_dir: Optional[str] = None,
    ) -> Optional[str]:
        if not isinstance(guid, str) or not guid:
            return None
        if (
            guid == "."
            or ".." in guid
            or "\x00" in guid
            or "/" in guid
            or "\\" in guid
            or ":" in guid
        ):
            return None
        base_dir = staging_dir if staging_dir is not None else self._cdp_download_staging_dir
        if not isinstance(base_dir, str) or not base_dir:
            return None
        try:
            base_real = os.path.realpath(base_dir)
            candidate_abs = os.path.join(base_real, guid)
            if os.path.islink(candidate_abs):
                return None
            candidate_real = os.path.realpath(candidate_abs)
            if (
                os.path.commonpath([base_real, candidate_real]) != base_real
                or candidate_real == base_real
                or os.path.dirname(candidate_real) != base_real
            ):
                return None
            return candidate_real
        except (ValueError, OSError):
            return None

    def _submit_cdp_download_task(self, origin_storage, origin_worker, task: WriteTask):
        with self.recorder.lock:
            same_worker = self.recorder.persistence_worker is origin_worker
        if same_worker and origin_worker is not None:
            return self.recorder.submit_storage_task(task)
        if origin_worker is not None:
            return origin_worker.submit(task)
        if origin_storage is not None and task.required:
            origin_storage.record_write_failure(
                f"PersistenceWorker unavailable for task {task.kind}",
                path=task.kind,
                required=True,
            )
        return SubmitResult(accepted=False, reason="CLOSED")

    def _cancel_cdp_download(self, guid: str, session=None) -> None:
        target_session = session if session is not None else self._browser_cdp_session
        if target_session is None:
            return
        try:
            target_session.send("Browser.cancelDownload", {"guid": guid})
        except Exception as exc:
            logger.debug("Browser.cancelDownload(%s) failed: %s", guid, exc)

    def _remove_staging_file_safe(self, path: Optional[str]) -> None:
        if not path:
            return
        try:
            if os.path.exists(path) and not os.path.islink(path):
                os.remove(path)
        except OSError:
            pass

    @staticmethod
    def _parse_cdp_byte_count(value: object) -> int:
        if isinstance(value, bool):
            return 0
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            return 0
        return parsed if parsed > 0 else 0

    def _enable_cdp_downloads(self, storage=None) -> bool:
        if (
            not self._cdp_attached
            or self.browser_mode == "main_chrome_cdp"
            or self.browser is None
            or not getattr(self.cfg, "enable_cdp", True)
        ):
            return False

        with self.recorder.lock:
            if (
                storage is not None
                and self.recorder.storage is not None
                and storage is not self.recorder.storage
            ):
                return False
            target_storage = storage if storage is not None else self.recorder.storage
            target_worker = self.recorder.persistence_worker

        if target_storage is None:
            return False

        new_session_fn = getattr(self.browser, "new_browser_cdp_session", None)
        if not callable(new_session_fn):
            with self._cdp_downloads_lock:
                self._cdp_download_capture_active = False
                self._cdp_download_staging_dir = None
                self._cdp_download_storage_ref = None
                self._cdp_download_worker_ref = None
            logger.warning(
                "CDP download capture unavailable in main_chrome mode "
                "(connect_over_cdp no_defaults=True): new_browser_cdp_session missing"
            )
            self.apply_capabilities(target_storage)
            return False

        staging_dir = os.path.join(target_storage.downloads_dir, ".cdp_staging")
        try:
            os.makedirs(staging_dir, exist_ok=True)
            dl_real = os.path.realpath(target_storage.downloads_dir)
            st_real = os.path.realpath(staging_dir)
            if (
                os.path.islink(staging_dir)
                or os.path.commonpath([dl_real, st_real]) != dl_real
                or st_real == dl_real
            ):
                raise OSError("Unsafe CDP staging directory")
        except (ValueError, OSError) as exc:
            with self._cdp_downloads_lock:
                self._cdp_download_capture_active = False
                self._cdp_download_staging_dir = None
                self._cdp_download_storage_ref = None
                self._cdp_download_worker_ref = None
            logger.warning(
                "CDP download capture unavailable in main_chrome mode "
                "(connect_over_cdp no_defaults=True): staging setup failed: %s",
                exc,
            )
            self.apply_capabilities(target_storage)
            return False

        try:
            session = self._browser_cdp_session
            if session is None:
                session = new_session_fn()
                self._browser_cdp_session = session
            if not self._cdp_download_listeners_attached:
                session.on("Browser.downloadWillBegin", self._on_cdp_download_will_begin)
                session.on("Browser.downloadProgress", self._on_cdp_download_progress)
                self._cdp_download_listeners_attached = True
            session.send(
                "Browser.setDownloadBehavior",
                {
                    "behavior": "allowAndName",
                    "downloadPath": staging_dir,
                    "eventsEnabled": True,
                },
            )
        except Exception as exc:
            logger.warning(
                "Browser.setDownloadBehavior rejected in main_chrome mode "
                "(connect_over_cdp no_defaults=True): %s",
                exc,
            )
            with self._cdp_downloads_lock:
                self._cdp_download_capture_active = False
                self._cdp_download_staging_dir = None
                self._cdp_download_storage_ref = None
                self._cdp_download_worker_ref = None
            try:
                os.rmdir(staging_dir)
            except OSError:
                pass
            self.apply_capabilities(target_storage)
            return False

        with self._cdp_downloads_lock:
            self._cdp_download_capture_active = True
            self._cdp_download_staging_dir = staging_dir
            self._cdp_download_storage_ref = target_storage
            self._cdp_download_worker_ref = target_worker
        self.apply_capabilities(target_storage)
        return True

    def _on_cdp_download_will_begin(self, event: dict) -> None:
        if not isinstance(event, dict) or not self.recorder.can_admit_new():
            return
        with self._cdp_downloads_lock:
            if not self._cdp_download_capture_active:
                return
            staging_dir = self._cdp_download_staging_dir
            bound_storage = self._cdp_download_storage_ref
            bound_worker = self._cdp_download_worker_ref
        if bound_storage is None:
            return

        guid = event.get("guid")
        staging_path = self._resolve_cdp_staging_path(guid, staging_dir)
        if staging_path is None:
            logger.warning("Ignoring CDP downloadWillBegin with unsafe guid: %r", guid)
            return

        with self.recorder.lock:
            if self.recorder.storage is not bound_storage:
                return
            self.recorder.seq_counter += 1
            seq = self.recorder.seq_counter
            self.interaction_counter += 1
            dl_id = f"dl-{self.interaction_counter:06d}"

        frame_id = str(event.get("frameId") or "unknown")
        page_id = "unknown"
        for pid, fids in list(self._page_frame_ids.items()):
            if frame_id in fids:
                page_id = pid
                break
        if page_id == "unknown":
            page_id = getattr(self.primary_page, "_page_id", None) or "unknown"

        from models import DownloadRecord

        record = DownloadRecord(
            download_id=dl_id,
            sequence=seq,
            page_id=page_id,
            frame_id=frame_id,
            timestamp=datetime.datetime.now().isoformat(),
            url=str(event.get("url") or ""),
            suggested_filename=str(event.get("suggestedFilename") or ""),
            capture_mode="main_chrome",
        )

        with self._cdp_downloads_lock:
            self._cdp_downloads_inflight[guid] = {
                "record": record,
                "origin_storage": bound_storage,
                "origin_worker": bound_worker,
                "seq": seq,
                "page_id": page_id,
                "staging_dir": staging_dir,
                "staging_path": staging_path,
                "cancelled_reason": None,
                "finalized": False,
            }

    def _on_cdp_download_progress(self, event: dict) -> None:
        if not isinstance(event, dict):
            return
        guid = event.get("guid")
        state = str(event.get("state") or "")

        with self._cdp_downloads_lock:
            entry = self._cdp_downloads_inflight.get(guid)
            if entry is None or entry["finalized"]:
                return

        staging_path = self._resolve_cdp_staging_path(guid, entry["staging_dir"])
        if staging_path is None:
            with self._cdp_downloads_lock:
                entry["finalized"] = True
                self._cdp_downloads_inflight.pop(guid, None)
            logger.warning("Ignoring CDP downloadProgress with unsafe guid: %r", guid)
            return

        total_bytes = self._parse_cdp_byte_count(event.get("totalBytes"))
        received_bytes = self._parse_cdp_byte_count(event.get("receivedBytes"))
        record = entry["record"]
        origin_storage = entry["origin_storage"]
        origin_worker = entry["origin_worker"]

        max_size = self.cfg.max_resource_size
        if total_bytes > max_size or received_bytes > max_size:
            with self._cdp_downloads_lock:
                if entry["finalized"]:
                    return
                entry["cancelled_reason"] = "SKIPPED_TOO_LARGE"
                entry["finalized"] = True
                self._cdp_downloads_inflight.pop(guid, None)
            self._cancel_cdp_download(guid)
            self._remove_staging_file_safe(staging_path)
            observed_size = max(total_bytes, received_bytes)
            record.success = False
            record.path = None
            record.size = observed_size
            record.sha256 = None
            record.status = "SKIPPED_TOO_LARGE"
            record.truncated = True
            record.error = f"exceeded max_resource_size ({observed_size} > {max_size})"
            self._submit_cdp_download_task(
                origin_storage,
                origin_worker,
                WriteTask(
                    kind="download",
                    payload=record,
                    estimated_bytes=512,
                    required=True,
                    seq=entry["seq"],
                ),
            )
            return

        if state == "completed":
            with self._cdp_downloads_lock:
                if entry["finalized"]:
                    return
                entry["finalized"] = True
                self._cdp_downloads_inflight.pop(guid, None)

            if not os.path.isfile(staging_path) or os.path.islink(staging_path):
                record.success = False
                record.path = None
                record.size = 0
                record.sha256 = None
                record.status = "FAILED"
                record.error = "CDP download file missing in staging directory"
                self._submit_cdp_download_task(
                    origin_storage,
                    origin_worker,
                    WriteTask(
                        kind="download",
                        payload=record,
                        estimated_bytes=512,
                        required=True,
                        seq=entry["seq"],
                    ),
                )
                return

            try:
                actual_size = os.path.getsize(staging_path)
            except OSError as exc:
                self._remove_staging_file_safe(staging_path)
                record.success = False
                record.path = None
                record.size = 0
                record.sha256 = None
                record.status = "FAILED"
                record.error = f"Failed to stat CDP staging download: {exc}"
                self._submit_cdp_download_task(
                    origin_storage,
                    origin_worker,
                    WriteTask(
                        kind="download",
                        payload=record,
                        estimated_bytes=512,
                        required=True,
                        seq=entry["seq"],
                    ),
                )
                return

            if actual_size > max_size:
                self._remove_staging_file_safe(staging_path)
                record.success = False
                record.path = None
                record.size = actual_size
                record.sha256 = None
                record.status = "SKIPPED_TOO_LARGE"
                record.truncated = True
                record.error = f"exceeded max_resource_size ({actual_size} > {max_size})"
                self._submit_cdp_download_task(
                    origin_storage,
                    origin_worker,
                    WriteTask(
                        kind="download",
                        payload=record,
                        estimated_bytes=512,
                        required=True,
                        seq=entry["seq"],
                    ),
                )
                return

            rel_path = origin_storage.predict_download_path(
                record.download_id,
                record.suggested_filename,
                record.url,
            )
            final_abs = os.path.join(origin_storage.capture_dir, *rel_path.split("/"))
            temp_abs = final_abs + ".tmp"
            try:
                os.replace(staging_path, temp_abs)
            except OSError as exc:
                self._remove_staging_file_safe(staging_path)
                self._remove_staging_file_safe(temp_abs)
                record.success = False
                record.path = None
                record.size = 0
                record.sha256 = None
                record.status = "FAILED"
                record.error = f"Failed to move CDP staging download: {exc}"
                self._submit_cdp_download_task(
                    origin_storage,
                    origin_worker,
                    WriteTask(
                        kind="download",
                        payload=record,
                        estimated_bytes=512,
                        required=True,
                        seq=entry["seq"],
                    ),
                )
                return

            res = self._submit_cdp_download_task(
                origin_storage,
                origin_worker,
                WriteTask(
                    kind="download_finalize",
                    payload=(record, temp_abs, rel_path),
                    estimated_bytes=512,
                    required=True,
                    seq=entry["seq"],
                ),
            )
            if not res.accepted:
                self._remove_staging_file_safe(temp_abs)
                logger.warning(
                    "CDP download_finalize rejected for %s (reason=%s); removed temp file",
                    record.download_id,
                    res.reason,
                )
                if res.reason not in ("CLOSED", "WORKER_CRASHED"):
                    record.success = False
                    record.path = None
                    record.size = 0
                    record.sha256 = None
                    record.status = "FAILED"
                    record.error = f"download_finalize rejected: {res.reason}"
                    self._submit_cdp_download_task(
                        origin_storage,
                        origin_worker,
                        WriteTask(
                            kind="download",
                            payload=record,
                            estimated_bytes=512,
                            required=True,
                            seq=entry["seq"],
                        ),
                    )
            return

        if state == "canceled":
            with self._cdp_downloads_lock:
                if entry["finalized"]:
                    return
                entry["finalized"] = True
                self._cdp_downloads_inflight.pop(guid, None)
            self._remove_staging_file_safe(staging_path)
            record.success = False
            record.path = None
            record.size = received_bytes
            record.sha256 = None
            record.status = "CANCELLED"
            record.error = "Download cancelled"
            self._submit_cdp_download_task(
                origin_storage,
                origin_worker,
                WriteTask(
                    kind="download",
                    payload=record,
                    estimated_bytes=512,
                    required=True,
                    seq=entry["seq"],
                ),
            )

    def _disable_cdp_downloads(self) -> None:
        with self._cdp_downloads_lock:
            inflight = list(self._cdp_downloads_inflight.items())
            self._cdp_downloads_inflight.clear()
            session = self._browser_cdp_session
            staging_dir = self._cdp_download_staging_dir
            was_active = self._cdp_download_capture_active
            self._cdp_download_capture_active = False
            self._cdp_download_staging_dir = None
            self._cdp_download_storage_ref = None
            self._cdp_download_worker_ref = None
            self._browser_cdp_session = None
            self._cdp_download_listeners_attached = False

        for guid, entry in inflight:
            if entry["finalized"]:
                continue
            entry["finalized"] = True
            self._cancel_cdp_download(guid, session=session)
            self._remove_staging_file_safe(entry["staging_path"])
            record = entry["record"]
            record.success = False
            record.path = None
            record.size = 0
            record.sha256 = None
            record.status = "CANCELLED"
            record.error = "Download cancelled on recording stop"
            self._submit_cdp_download_task(
                entry["origin_storage"],
                entry["origin_worker"],
                WriteTask(
                    kind="download",
                    payload=record,
                    estimated_bytes=512,
                    required=True,
                    seq=entry["seq"],
                ),
            )

        if session is not None:
            if was_active:
                try:
                    session.send("Browser.setDownloadBehavior", {"behavior": "default"})
                except Exception as exc:
                    logger.debug("Browser.setDownloadBehavior(default) failed: %s", exc)
            for ev_name, handler in (
                ("Browser.downloadWillBegin", self._on_cdp_download_will_begin),
                ("Browser.downloadProgress", self._on_cdp_download_progress),
            ):
                for method_name in ("remove_listener", "off"):
                    fn = getattr(session, method_name, None)
                    if callable(fn):
                        try:
                            fn(ev_name, handler)
                        except Exception:
                            pass
                        break
            detach_fn = getattr(session, "detach", None)
            if callable(detach_fn):
                try:
                    detach_fn()
                except Exception as exc:
                    logger.debug("Browser CDP session detach failed: %s", exc)

        if staging_dir and os.path.isdir(staging_dir) and not os.path.islink(staging_dir):
            try:
                for name in os.listdir(staging_dir):
                    entry_path = self._resolve_cdp_staging_path(name, staging_dir)
                    if entry_path is not None and os.path.isfile(entry_path) and not os.path.islink(entry_path):
                        try:
                            os.remove(entry_path)
                        except OSError:
                            pass
                os.rmdir(staging_dir)
            except OSError:
                pass

    def _on_download(self, page_id, download):
        if not self.recorder.can_admit_new():
            return
        # Playwright download object
        self._enqueue_command({
            "action": "record_download",
            "page_id": page_id,
            "download": download
        }, critical=True)

    def _handle_download(self, page_id, download):
        if not self.recorder.can_admit_new():
            return
        if self._cdp_attached and self._cdp_download_capture_active:
            return
        url = download.url
        suggested_filename = download.suggested_filename

        frame_id = "unknown"
        try:
            dl_page = getattr(download, "page", None)
            main_frame = getattr(dl_page, "main_frame", None) if dl_page is not None else None
            if main_frame is not None:
                frame_id = self.recorder.frame_registry.get_cdp_frame_id(main_frame) or "unknown"
        except Exception:
            frame_id = "unknown"

        capture_mode = "main_chrome" if self._cdp_attached else "isolated"

        # Capture originating session's storage and worker BEFORE yielding inside
        # download.save_as() so a Stop -> Start Recording cycle can never route
        # Session A's temp file or record into Session B's worker/storage.
        with self.recorder.lock:
            origin_storage = self.recorder.storage
            origin_worker = self.recorder.persistence_worker
            self.recorder.seq_counter += 1
            seq = self.recorder.seq_counter
            self.interaction_counter += 1
            dl_id = f"dl-{self.interaction_counter:06d}"

        def _submit_origin_task(task: WriteTask):
            with self.recorder.lock:
                same_worker = self.recorder.persistence_worker is origin_worker
            if same_worker and origin_worker is not None:
                return self.recorder.submit_storage_task(task)
            if origin_worker is None:
                if origin_storage is not None and task.required:
                    origin_storage.record_write_failure(
                        f"PersistenceWorker unavailable for task {task.kind}",
                        path=task.kind,
                        required=True,
                    )
                from persistence_worker import SubmitResult
                return SubmitResult(accepted=False, reason="CLOSED")
            return origin_worker.submit(task)

        import datetime
        from models import DownloadRecord

        record = DownloadRecord(
            download_id=dl_id,
            sequence=seq,
            page_id=page_id,
            frame_id=frame_id,
            timestamp=datetime.datetime.now().isoformat(),
            url=url,
            suggested_filename=suggested_filename,
            capture_mode=capture_mode,
        )

        if self._cdp_attached:
            record.success = False
            record.path = None
            record.size = 0
            record.sha256 = None
            record.status = "UNSUPPORTED_CDP_MODE"
            record.error = (
                "Downloads are unsupported in main_chrome mode "
                "(connect_over_cdp no_defaults=True)"
            )
            _submit_origin_task(
                WriteTask(
                    kind="download",
                    payload=record,
                    estimated_bytes=512,
                    required=True,
                    seq=seq,
                )
            )
            return

        if origin_storage is None:
            return

        rel_path = origin_storage.predict_download_path(dl_id, suggested_filename, url)
        final_abs = os.path.join(origin_storage.capture_dir, *rel_path.split("/"))
        temp_abs = final_abs + ".tmp"

        # Note: in Playwright Sync API, download.save_as() yields to concurrent
        # network callbacks via greenlet switching, but pauses draining subsequent
        # command_queue items until the download completes or is cancelled.
        # max_resource_size is enforced post-save_as() (no streaming abort hook).
        active_set = self._active_downloads.setdefault(page_id, set())
        active_set.add(download)
        failure = None
        save_exc = None
        try:
            download.save_as(temp_abs)
            failure = download.failure()
        except Exception as exc:
            save_exc = exc
            try:
                failure = download.failure()
            except Exception:
                pass
        finally:
            active_set.discard(download)
            if not active_set and self._active_downloads.get(page_id) is active_set:
                self._active_downloads.pop(page_id, None)
            try:
                download.delete()
            except Exception:
                pass

        if save_exc is None and failure is None and os.path.isfile(temp_abs):
            try:
                file_size = os.path.getsize(temp_abs)
            except OSError as exc:
                file_size = None
                save_exc = exc
            else:
                if file_size > self.cfg.max_resource_size:
                    try:
                        os.remove(temp_abs)
                    except OSError:
                        pass
                    record.success = False
                    record.path = None
                    record.size = file_size
                    record.sha256 = None
                    record.status = "SKIPPED_TOO_LARGE"
                    record.truncated = True
                    record.error = (
                        f"exceeded max_resource_size ({file_size} > {self.cfg.max_resource_size})"
                    )
                    _submit_origin_task(
                        WriteTask(
                            kind="download",
                            payload=record,
                            estimated_bytes=512,
                            required=True,
                            seq=seq,
                        )
                    )
                    return

                res = _submit_origin_task(
                    WriteTask(
                        kind="download_finalize",
                        payload=(record, temp_abs, rel_path),
                        estimated_bytes=512,
                        required=True,
                        seq=seq,
                    )
                )
                if not res.accepted:
                    try:
                        os.remove(temp_abs)
                    except OSError:
                        pass
                    logger.warning(
                        "download_finalize rejected for %s (reason=%s); removed temp file",
                        dl_id,
                        res.reason,
                    )
                    if res.reason not in ("CLOSED", "WORKER_CRASHED"):
                        record.success = False
                        record.path = None
                        record.size = 0
                        record.sha256 = None
                        record.status = "FAILED"
                        record.error = f"download_finalize rejected: {res.reason}"
                        _submit_origin_task(
                            WriteTask(
                                kind="download",
                                payload=record,
                                estimated_bytes=512,
                                required=True,
                                seq=seq,
                            )
                        )
                return

        try:
            if os.path.exists(temp_abs):
                os.remove(temp_abs)
        except OSError:
            pass
        msg = str(failure or save_exc or "download file missing after save_as")
        record.success = False
        record.path = None
        record.size = 0
        record.sha256 = None
        record.status = "CANCELLED" if "cancel" in msg.lower() else "FAILED"
        record.error = msg
        _submit_origin_task(
            WriteTask(
                kind="download",
                payload=record,
                estimated_bytes=512,
                required=True,
                seq=seq,
            )
        )

    def _on_dom_snapshot_trigger(self, source, payload):
        if not self.running or not self.recorder.can_admit_new():
            return
        if not self.cfg.enable_dom_snapshots:
            return
        page = source.get("page") if isinstance(source, dict) else None
        if page is None:
            return
        page_id = getattr(page, "_page_id", None)
        if not page_id or page_id not in self.pages_by_id:
            return
        reason = "spa_navigation"
        if isinstance(payload, dict) and payload.get("reason"):
            reason = str(payload["reason"])
        self._enqueue_command(
            {
                "action": "capture_dom",
                "reason": reason,
                "page_id": page_id,
            },
            critical=False,
        )

    def _on_mutation(self, source, payload):
        if not self.recorder.can_admit_new():
            return
        self._enqueue_command({
            "action": "record_mutation",
            "source": source,
            "payload": payload
        }, critical=False)

    def _on_interaction(self, source, payload):
        if not self.recorder.can_admit_new():
            return
        self._enqueue_command({
            "action": "record_interaction",
            "source": source,
            "payload": payload
        }, critical=False)

    def _handle_mutation(self, source, payload):
        if not self.recorder.can_admit_new():
            return
        page = source.get("page")
        frame = source.get("frame")
        if not page or not frame:
            return
            
        page_id = getattr(page, '_page_id', 'unknown')
        canonical_frame_id = self.recorder.frame_registry.get_cdp_frame_id(frame) or "unknown"
        
        with self.recorder.lock:
            self.recorder.seq_counter += 1
            seq = self.recorder.seq_counter
            self.interaction_counter += 1
            mut_id = f"mut-{self.interaction_counter:06d}"
        
        import datetime
        from models import MutationRecord
        record = MutationRecord(
            mutation_id=mut_id,
            sequence=seq,
            page_id=page_id,
            frame_id=canonical_frame_id,
            timestamp=datetime.datetime.now().isoformat(),
            mutations=payload
        )
        try:
            est_bytes = max(
                256,
                len(json.dumps(record.to_dict(), ensure_ascii=False, default=str).encode("utf-8")),
            )
        except Exception:
            est_bytes = 512 + (len(payload) * 128 if isinstance(payload, list) else 0)
        self.recorder.submit_storage_task(
            WriteTask(
                kind="mutation",
                payload=record,
                estimated_bytes=est_bytes,
                required=True,
                seq=seq,
            )
        )

    def _build_frame_target_chain(self, frame) -> list:
        """Walk the Playwright frame hierarchy from root to `frame`, collecting
        the data-r-id of each <iframe> element that contains a child frame.

        Returns an ordered list of data-r-id strings representing the iframe
        element chain from the top-level document to the given frame.
        Empty list means the frame IS the top-level main frame.

        Never uses CDP frame_id as the sole identity.
        Never uses URL-only matching.
        If the data-r-id cannot be resolved for any iframe element in the chain,
        that entry is recorded as "UNKNOWN" rather than omitted, so replay can
        detect the ambiguity explicitly and fail visibly.
        """
        if frame is None:
            return []
        chain = []
        current = frame
        try:
            while True:
                parent = current.parent_frame
                if parent is None:
                    # current is the top-level main frame; no iframe element above it
                    break
                try:
                    iframe_el = current.frame_element()
                    rid = None
                    try:
                        rid = parent.evaluate(
                            "(el) => window.__recorder_getNodeId ? window.__recorder_getNodeId(el) : (el && el.getAttribute ? el.getAttribute('data-r-id') : null)",
                            iframe_el,
                        )
                    except Exception:
                        rid = iframe_el.get_attribute("data-r-id")
                    chain.append(rid if rid else "UNKNOWN")
                except Exception:
                    chain.append("UNKNOWN")
                current = parent
        except Exception:
            pass
        chain.reverse()  # root-to-leaf order
        return chain

    def _handle_interaction(self, source, payload):
        if not self.recorder.can_admit_new():
            return
        page = source.get("page")
        frame = source.get("frame")
        if not page or not frame:
            return
            
        page_id = getattr(page, '_page_id', 'unknown')
        canonical_frame_id = self.recorder.frame_registry.get_cdp_frame_id(frame) or "unknown"

        with self.recorder.lock:
            self.recorder.seq_counter += 1
            seq = self.recorder.seq_counter
            self.interaction_counter += 1
            interaction_id = f"int-{self.interaction_counter:06d}"
        
        import datetime
        from models import InteractionRecord
        
        target_value = payload.get("target_value")
        # Always record value — no filtering
        value_recorded = target_value is not None

        # Build the iframe element chain for OOPIF-safe frame identity.
        # This does NOT retain the frame object; it extracts data-r-id strings immediately.
        frame_target_chain = self._build_frame_target_chain(frame)

        record = InteractionRecord(
            interaction_id=interaction_id,
            sequence=seq,
            page_id=page_id,
            frame_id=canonical_frame_id,
            timestamp=datetime.datetime.now().isoformat(),
            event_type=payload.get("event_type"),
            target_tag=payload.get("target_tag"),
            target_selector=payload.get("target_selector"),
            target_id=payload.get("target_id"),
            target_text=payload.get("target_text"),
            target_value=target_value,
            value_recorded=value_recorded,
            coordinates=payload.get("coordinates"),
            scroll_x=payload.get("scroll_x"),
            scroll_y=payload.get("scroll_y"),
            key=payload.get("key"),
            modifiers=payload.get("modifiers"),
            key_code=payload.get("key_code"),
            repeat=payload.get("repeat"),
            clipboard_data=payload.get("clipboard_data"),
            files=payload.get("files"),
            dom_snapshot_id=self.latest_dom_id.get(canonical_frame_id),
            navigation_id=self.latest_nav_id.get(canonical_frame_id),
            is_trusted=payload.get("is_trusted", False),
            frame_target_chain=frame_target_chain
        )
        try:
            est_bytes = max(
                256,
                len(json.dumps(record.to_dict(), ensure_ascii=False, default=str).encode("utf-8")),
            )
        except Exception:
            est_bytes = 512
        self.recorder.submit_storage_task(
            WriteTask(
                kind="interaction",
                payload=record,
                estimated_bytes=est_bytes,
                required=True,
                seq=seq,
            )
        )
        if str(getattr(self.cfg, "screenshot_mode", "off") or "off").lower() == "interaction":
            now_mono = time.monotonic()
            if (now_mono - self._last_interaction_ss_mono) >= 0.5:
                self._last_interaction_ss_mono = now_mono
                self._capture_screenshot(page, page_id, "interaction")
