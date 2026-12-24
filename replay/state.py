"""
replay/state.py — Opt-in state seeding, SSE synthesis, and dialog replay helpers.

Provides cohesive, stdlib-only helpers consumed by ReplaySession and
NetworkInterceptor for Phase 15 opt-in replay expansion flags:
    - --seed-storage  (RPL-08): earliest per-origin Web Storage snapshots from
      web_storage.jsonl and Playwright-normalized cookies from
      session.json["context_cookies"].
    - --replay-sse    (RPL-09): transaction_sequence-keyed SSE grouping and
      CRLF-safe W3C text/event-stream framing synthesis.
    - --replay-dialogs (RPL-10): (type, message) FIFO dialog replay controller.

All values (cookies, localStorage, sessionStorage, SSE data, dialog user_input)
are preserved unredacted. No new dependencies are used.
"""

from __future__ import annotations

from collections import deque
import json
import math
from typing import Callable, Deque, Dict, Iterable, List, Optional, Sequence, Tuple

from replay.errors import ReplayFatal, ReplayWarning

_STORAGE_KEYS = ("localStorage", "sessionStorage")

# Non-polluting once-per-origin marker stored inside window.name so reloads and
# same-origin navigations do not overwrite runtime storage mutations without
# adding enumerable keys to localStorage, sessionStorage, document.cookie, or
# history.state. Tradeoff: apps that overwrite or inspect window.name directly
# could clear or observe this marker; unrelated window.name text is preserved.
_SEED_MARKER_START = "__BR_SEEDED_ORIGINS__:"
_SEED_MARKER_END = ":END_BR__"

_SAME_SITE_MAP = {
    "strict": "Strict",
    "lax": "Lax",
    "none": "None",
    "no_restriction": "None",
}


# ---------------------------------------------------------------------------
# Web Storage seeding helpers (RPL-08)
# ---------------------------------------------------------------------------

def select_earliest_storage_snapshots(
    records: Iterable[dict],
) -> Tuple[Dict[str, Dict[str, Dict[str, str]]], List[str], int]:
    """Select the earliest seedable ``kind == "snapshot"`` record per origin.

    Uses the real ``storage_probes.py`` / ``browser_manager.py`` schema:
    ``storages: {"localStorage": {...}, "sessionStorage": {...}}`` where either
    key may be omitted when empty. Entries whose value is ``None`` are skipped
    (never coerced to ``"None"``), and full unredacted string values are kept.

    A snapshot is seedable only when at least one of ``localStorage`` or
    ``sessionStorage`` contains at least one entry, preventing empty or
    mismatched-key snapshots from falsely clearing the ``"web storage"``
    UnsupportedReplayFeature flag.

    Returns ``(snapshots_by_origin, truncated_origins, total_rows)``.
    """
    snapshots: Dict[str, Dict[str, Dict[str, str]]] = {}
    truncated_origins: List[str] = []
    total_rows = 0

    for record in records:
        total_rows += 1
        if not isinstance(record, dict):
            continue
        if record.get("kind") != "snapshot":
            continue

        origin = record.get("origin")
        if not isinstance(origin, str) or not origin:
            continue
        if origin in snapshots:
            continue

        storages = record.get("storages")
        if not isinstance(storages, dict):
            continue

        normalized: Dict[str, Dict[str, str]] = {}
        for store_name in _STORAGE_KEYS:
            raw_store = storages.get(store_name)
            cleaned: Dict[str, str] = {}
            if isinstance(raw_store, dict):
                for key, value in raw_store.items():
                    if value is None:
                        continue
                    cleaned[str(key)] = str(value)
            normalized[store_name] = cleaned

        if not normalized["localStorage"] and not normalized["sessionStorage"]:
            continue

        snapshots[origin] = normalized
        if record.get("truncated"):
            truncated_origins.append(origin)

    return snapshots, truncated_origins, total_rows


def build_storage_init_script(
    snapshots: Dict[str, Dict[str, Dict[str, str]]],
) -> str:
    """Build a safe, non-polluting once-per-origin ``add_init_script`` payload.

    Tradeoff: the once-per-origin guard stores a JSON array marker segment
    (``__BR_SEEDED_ORIGINS__:[...]:END_BR__``) inside ``window.name`` while
    preserving any unrelated application text in ``window.name``. This keeps
    ``localStorage.length``, ``Object.keys(localStorage)``, ``sessionStorage``,
    ``document.cookie``, and ``history.state`` completely unpolluted.

    Security: the JSON payload escapes ``<``, ``>``, and ``&`` to Unicode
    escapes so embedded script tags cannot break out of script contexts, and
    origin lookup uses ``Object.prototype.hasOwnProperty.call`` so prototype
    keys can never match.
    """
    payload = (
        json.dumps(snapshots, ensure_ascii=True)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
    marker_start = json.dumps(_SEED_MARKER_START, ensure_ascii=True)
    marker_end = json.dumps(_SEED_MARKER_END, ensure_ascii=True)

    return (
        "(function(){\n"
        "  try {\n"
        f"    var SNAPSHOTS = {payload};\n"
        f"    var START = {marker_start};\n"
        f"    var END = {marker_end};\n"
        "    var origin = '';\n"
        "    try { origin = window.location.origin; } catch (_) { return; }\n"
        "    if (!origin || !Object.prototype.hasOwnProperty.call(SNAPSHOTS, origin)) { return; }\n"
        "    try {\n"
        "      if (window.top !== window && window.top.location.origin === origin) { return; }\n"
        "    } catch (_) {\n"
        "      // Cross-origin iframe: still seed its own origin once.\n"
        "    }\n"
        "    var rawName = '';\n"
        "    try { rawName = typeof window.name === 'string' ? window.name : ''; } catch (_) { rawName = ''; }\n"
        "    var seeded = [];\n"
        "    var sIdx = rawName.indexOf(START);\n"
        "    var eIdx = sIdx !== -1 ? rawName.indexOf(END, sIdx + START.length) : -1;\n"
        "    if (sIdx !== -1 && eIdx !== -1) {\n"
        "      try {\n"
        "        var parsed = JSON.parse(rawName.slice(sIdx + START.length, eIdx));\n"
        "        if (Array.isArray(parsed)) { seeded = parsed; }\n"
        "      } catch (_) {\n"
        "        seeded = [];\n"
        "      }\n"
        "    }\n"
        "    if (seeded.indexOf(origin) !== -1) { return; }\n"
        "    var entry = SNAPSHOTS[origin];\n"
        "    if (entry && entry.localStorage && typeof entry.localStorage === 'object') {\n"
        "      try {\n"
        "        var lsKeys = Object.keys(entry.localStorage);\n"
        "        for (var i = 0; i < lsKeys.length; i++) {\n"
        "          window.localStorage.setItem(lsKeys[i], entry.localStorage[lsKeys[i]]);\n"
        "        }\n"
        "      } catch (_) {}\n"
        "    }\n"
        "    if (entry && entry.sessionStorage && typeof entry.sessionStorage === 'object') {\n"
        "      try {\n"
        "        var ssKeys = Object.keys(entry.sessionStorage);\n"
        "        for (var j = 0; j < ssKeys.length; j++) {\n"
        "          window.sessionStorage.setItem(ssKeys[j], entry.sessionStorage[ssKeys[j]]);\n"
        "        }\n"
        "      } catch (_) {}\n"
        "    }\n"
        "    seeded.push(origin);\n"
        "    var segment = START + JSON.stringify(seeded) + END;\n"
        "    try {\n"
        "      if (sIdx !== -1 && eIdx !== -1) {\n"
        "        window.name = rawName.slice(0, sIdx) + segment + rawName.slice(eIdx + END.length);\n"
        "      } else {\n"
        "        window.name = rawName + segment;\n"
        "      }\n"
        "    } catch (_) {}\n"
        "  } catch (_) {}\n"
        "})();"
    )


# ---------------------------------------------------------------------------
# Cookie normalization helper (RPL-08)
# ---------------------------------------------------------------------------

def normalize_cookie_for_playwright(cookie: dict) -> Optional[dict]:
    """Normalize one ``session.json["context_cookies"]`` entry for Playwright.

    Preserves full unredacted ``name`` and ``value``. Allowlists only fields
    accepted by ``BrowserContext.add_cookies()`` and strips Chromium-specific
    extras (``partitionKey``, ``sourceScheme``, ``sourcePort``, ``priority``,
    ``sameParty``, etc.). Prefers ``domain`` + ``path`` over ``url`` so both
    are never supplied together.
    """
    if not isinstance(cookie, dict):
        return None

    name = cookie.get("name")
    value = cookie.get("value")
    if not isinstance(name, str) or not name or not isinstance(value, str):
        return None

    normalized: Dict[str, object] = {
        "name": name,
        "value": value,
    }

    domain = cookie.get("domain")
    url = cookie.get("url")
    if isinstance(domain, str) and domain:
        normalized["domain"] = domain
        path = cookie.get("path")
        normalized["path"] = path if isinstance(path, str) and path else "/"
    elif isinstance(url, str) and url:
        normalized["url"] = url
    else:
        return None

    http_only = cookie.get("httpOnly")
    if isinstance(http_only, bool):
        normalized["httpOnly"] = http_only

    secure = cookie.get("secure")
    if isinstance(secure, bool):
        normalized["secure"] = secure

    expires = cookie.get("expires")
    if (
        isinstance(expires, (int, float))
        and not isinstance(expires, bool)
        and math.isfinite(expires)
    ):
        normalized["expires"] = expires

    same_site = cookie.get("sameSite")
    if isinstance(same_site, str):
        mapped = _SAME_SITE_MAP.get(same_site.strip().lower())
        if mapped is not None:
            normalized["sameSite"] = mapped

    return normalized


# ---------------------------------------------------------------------------
# SSE partitioning and W3C framing synthesis (RPL-09)
# ---------------------------------------------------------------------------

def partition_sse_events(
    records: Iterable[dict],
) -> Tuple[Dict[int, List[dict]], int]:
    """Group ``sse.jsonl`` rows strictly by integer ``transaction_sequence``.

    Rows with ``transaction_sequence=None`` or non-integer/bool values are
    counted as uncorrelated so they remain honestly reported as unsupported.
    """
    sse_by_seq: Dict[int, List[dict]] = {}
    uncorrelated_count = 0

    for record in records:
        if not isinstance(record, dict):
            uncorrelated_count += 1
            continue
        seq = record.get("transaction_sequence")
        if isinstance(seq, int) and not isinstance(seq, bool):
            sse_by_seq.setdefault(seq, []).append(record)
        else:
            uncorrelated_count += 1

    return sse_by_seq, uncorrelated_count


def synthesize_sse_body(events: Sequence[dict]) -> Tuple[bytes, bool]:
    """Synthesize W3C ``text/event-stream`` wire bytes for correlated SSE events.

    Strips CR/LF from ``sse_event_id`` and ``event_name`` to prevent CRLF/frame
    injection, omits ``event:`` when empty or ``"message"``, splits multi-line
    ``data`` with a ``data: `` prefix per line, and terminates each frame with
    ``\\n\\n``. Returns ``(payload_bytes, any_truncated)``.
    """
    if not events:
        return b"", False

    any_truncated = False
    chunks: List[str] = []

    for event in events:
        if not isinstance(event, dict):
            continue
        if event.get("truncated"):
            any_truncated = True

        lines: List[str] = []

        event_id = event.get("sse_event_id")
        if event_id is not None:
            safe_id = str(event_id).replace("\r", "").replace("\n", "")
            lines.append(f"id: {safe_id}")

        event_name = event.get("event_name")
        if isinstance(event_name, str) and event_name and event_name != "message":
            safe_name = event_name.replace("\r", "").replace("\n", "")
            lines.append(f"event: {safe_name}")

        raw_data = event.get("data")
        data_str = "" if raw_data is None else str(raw_data)
        normalized_data = data_str.replace("\r\n", "\n").replace("\r", "\n")
        for line in normalized_data.split("\n"):
            lines.append(f"data: {line}")

        chunks.append("\n".join(lines) + "\n\n")

    return "".join(chunks).encode("utf-8"), any_truncated


# ---------------------------------------------------------------------------
# Dialog replay controller (RPL-10)
# ---------------------------------------------------------------------------

class DialogReplayer:
    """Matches live Playwright dialog events to recorded ``dialogs.jsonl`` rows.

    Matches by ``(type.lower(), message)`` in FIFO order. Always resolves every
    live dialog inside ``try/except Exception`` so unexpected or errored
    dialogs never hang Chromium.
    """

    def __init__(
        self,
        strict: bool,
        on_warning: Callable[[ReplayWarning], None],
        on_fatal: Callable[[ReplayFatal], None],
    ) -> None:
        self.strict = strict
        self._on_warning = on_warning
        self._on_fatal = on_fatal
        self._queues: Dict[Tuple[str, str], Deque[dict]] = {}
        self.total_loaded: int = 0
        self._unresolved_count: int = 0
        self._unrecognized_actions: List[str] = []

    def load(self, records: Iterable[dict]) -> int:
        """Load recorded ``dialogs.jsonl`` rows into per-key FIFO queues."""
        for row in records:
            if not isinstance(row, dict):
                continue
            key = (
                str(row.get("type", "") or "").lower(),
                str(row.get("message", "") or ""),
            )
            self._queues.setdefault(key, deque()).append(row)
            self.total_loaded += 1
        return self.total_loaded

    @property
    def unconsumed_count(self) -> int:
        return sum(len(q) for q in self._queues.values())

    @property
    def unresolved_count(self) -> int:
        return self._unresolved_count

    def handle_dialog(self, dialog) -> None:
        """Respond to a single live Playwright ``Dialog`` event safely."""
        try:
            dtype = str(getattr(dialog, "type", "") or "").lower()
            message = str(getattr(dialog, "message", "") or "")
            key = (dtype, message)

            queue = self._queues.get(key)
            if not queue:
                dialog.dismiss()
                msg = (
                    f"Unexpected live {dtype or 'unknown'} dialog during replay "
                    f"(message={message!r}); dismissed"
                )
                if self.strict:
                    self._on_fatal(
                        ReplayFatal(msg, dialog_type=dtype, dialog_message=message)
                    )
                else:
                    self._on_warning(
                        ReplayWarning(msg, dialog_type=dtype, dialog_message=message)
                    )
                return

            row = queue.popleft()
            action = str(row.get("action", "") or "")

            if action == "accepted":
                if dtype == "prompt":
                    user_input = row.get("user_input")
                    prompt_text = "" if user_input is None else str(user_input)
                    dialog.accept(prompt_text=prompt_text)
                else:
                    dialog.accept()
            elif action == "dismissed":
                dialog.dismiss()
            else:
                dialog.dismiss()
                self._unresolved_count += 1
                if action not in ("error", "unknown_open_at_close"):
                    self._unrecognized_actions.append(action)
                msg = (
                    f"Recorded {dtype or 'unknown'} dialog has unresolved "
                    f"action={action!r} (message={message!r}); dismissed"
                )
                self._on_warning(
                    ReplayWarning(
                        msg,
                        dialog_type=dtype,
                        dialog_message=message,
                        action=action,
                    )
                )
                if self.strict:
                    self._on_fatal(
                        ReplayFatal(
                            msg,
                            dialog_type=dtype,
                            dialog_message=message,
                            action=action,
                        )
                    )
        except Exception as exc:
            try:
                dialog.dismiss()
            except Exception:
                pass
            msg = f"Failed to handle live dialog: {exc}"
            if self.strict:
                self._on_fatal(ReplayFatal(msg, detail=str(exc)))
            else:
                self._on_warning(ReplayWarning(msg, detail=str(exc)))
