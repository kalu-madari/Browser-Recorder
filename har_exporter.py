"""Standalone HAR 1.2 exporter built on top of `replay.loader.RecordingLoader`.

Supports schema v1, v2, and v3 capture directories without mutating the source
capture directory. Preserves full unredacted headers, cookies, post data, and
bounded inline response bodies (UTF-8 text or base64 binary).
"""

from __future__ import annotations

import base64
import json
import os
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qsl, urlsplit

from replay.loader import RecordingLoader


_TEXT_MIME_SUBSTRINGS = (
    "text/",
    "json",
    "xml",
    "javascript",
    "ecmascript",
    "css",
    "html",
    "svg",
    "x-www-form-urlencoded",
)


def _is_text_mime(content_type: str) -> bool:
    low = (content_type or "").lower()
    return any(tok in low for tok in _TEXT_MIME_SUBSTRINGS)


def _headers_to_har(headers: Optional[Dict[str, Any]]) -> List[Dict[str, str]]:
    if not isinstance(headers, dict):
        return []
    out: List[Dict[str, str]] = []
    for k, v in headers.items():
        if v is None:
            continue
        out.append({"name": str(k), "value": str(v)})
    return out


def _cookies_to_har(cookies: Any) -> List[Dict[str, Any]]:
    if not isinstance(cookies, list):
        return []
    out: List[Dict[str, Any]] = []
    for c in cookies:
        if not isinstance(c, dict):
            continue
        out.append({
            "name": str(c.get("name", "")),
            "value": str(c.get("value", "")),
            "path": str(c.get("path", "/")),
            "domain": str(c.get("domain", "")),
            "httpOnly": bool(c.get("httpOnly", False)),
            "secure": bool(c.get("secure", False)),
        })
    return out


def _query_to_har(url: str) -> List[Dict[str, str]]:
    try:
        query = urlsplit(url).query
        if not query:
            return []
        return [{"name": k, "value": v} for k, v in parse_qsl(query, keep_blank_values=True)]
    except Exception:
        return []


def _iso_utc(ts: Optional[str]) -> str:
    if not ts:
        return "1970-01-01T00:00:00.000Z"
    s = str(ts)
    if s.endswith("Z") or "+" in s[10:] or "-" in s[10:]:
        return s
    return s + "Z"


def _build_content(
    loader: RecordingLoader,
    txn: dict,
    *,
    include_bodies: bool,
    max_body_bytes: int,
) -> Dict[str, Any]:
    res_meta = txn.get("resource") if isinstance(txn.get("resource"), dict) else None
    mime_type = (
        (res_meta.get("mime_type") if res_meta else None)
        or txn.get("content_type")
        or "application/octet-stream"
    )
    size = int(res_meta.get("size", 0) or 0) if res_meta else 0
    content: Dict[str, Any] = {
        "size": size,
        "mimeType": str(mime_type),
    }
    if not include_bodies or not res_meta:
        return content
    if max_body_bytes >= 0 and size > max_body_bytes:
        content["comment"] = f"Body omitted (size {size} > max_body_bytes {max_body_bytes})"
        return content
    raw = loader.load_response_body(txn)
    if raw is None:
        return content
    if max_body_bytes >= 0 and len(raw) > max_body_bytes:
        content["comment"] = f"Body omitted (size {len(raw)} > max_body_bytes {max_body_bytes})"
        return content
    if _is_text_mime(str(mime_type)):
        try:
            content["text"] = raw.decode("utf-8")
        except UnicodeDecodeError:
            content["text"] = base64.b64encode(raw).decode("ascii")
            content["encoding"] = "base64"
    else:
        content["text"] = base64.b64encode(raw).decode("ascii")
        content["encoding"] = "base64"
    return content


def _build_pages(loader: RecordingLoader) -> List[Dict[str, Any]]:
    pages: List[Dict[str, Any]] = []
    seen = set()
    for nav in loader.iter_navigations():
        pid = nav.get("page_id")
        if not pid or pid in seen:
            continue
        seen.add(pid)
        pages.append({
            "startedDateTime": _iso_utc(nav.get("timestamp")),
            "id": str(pid),
            "title": str(nav.get("to_url") or pid),
            "pageTimings": {
                "onContentLoad": -1,
                "onLoad": -1,
            },
        })
    return pages


def _build_entry(
    loader: RecordingLoader,
    txn: dict,
    *,
    include_bodies: bool,
    max_body_bytes: int,
) -> Dict[str, Any]:
    url = str(txn.get("url") or "")
    method = str(txn.get("method") or "GET").upper()
    req_headers = _headers_to_har(txn.get("request_headers"))
    resp_headers = _headers_to_har(txn.get("response_headers"))
    req_cookies = _cookies_to_har(txn.get("request_cookies"))
    post_data_raw = txn.get("post_data")
    post_body_size = len(post_data_raw.encode("utf-8")) if isinstance(post_data_raw, str) else 0

    req_obj: Dict[str, Any] = {
        "method": method,
        "url": url,
        "httpVersion": "HTTP/1.1",
        "cookies": req_cookies,
        "headers": req_headers,
        "queryString": _query_to_har(url),
        "headersSize": -1,
        "bodySize": post_body_size,
    }
    if isinstance(post_data_raw, str) and post_data_raw:
        req_mime = ""
        for h in req_headers:
            if h["name"].lower() == "content-type":
                req_mime = h["value"]
                break
        req_obj["postData"] = {
            "mimeType": req_mime or "application/octet-stream",
            "text": post_data_raw,
        }

    content = _build_content(
        loader,
        txn,
        include_bodies=include_bodies,
        max_body_bytes=max_body_bytes,
    )
    resp_obj: Dict[str, Any] = {
        "status": int(txn.get("status") or 0),
        "statusText": str(txn.get("status_text") or ""),
        "httpVersion": "HTTP/1.1",
        "cookies": [],
        "headers": resp_headers,
        "content": content,
        "redirectURL": "",
        "headersSize": -1,
        "bodySize": int(content.get("size", 0) or 0),
    }
    for h in resp_headers:
        if h["name"].lower() == "location":
            resp_obj["redirectURL"] = h["value"]
            break

    entry: Dict[str, Any] = {
        "pageref": str(txn.get("page_id") or "page-001"),
        "startedDateTime": _iso_utc(txn.get("request_time")),
        "time": 0,
        "request": req_obj,
        "response": resp_obj,
        "cache": {},
        "timings": {
            "send": 0,
            "wait": 0,
            "receive": 0,
        },
    }
    if txn.get("sequence") is not None:
        entry["_sequence"] = txn.get("sequence")
    if txn.get("tls_security_details"):
        entry["_tlsSecurityDetails"] = txn.get("tls_security_details")
    prov = txn.get("response_provenance")
    if isinstance(prov, dict):
        remote_ip = prov.get("remote_ip")
        if isinstance(remote_ip, str) and remote_ip:
            entry["serverIPAddress"] = remote_ip
        conn_id = prov.get("connection_id")
        if conn_id is not None and not isinstance(conn_id, bool):
            conn_str = str(conn_id)
            if conn_str:
                entry["connection"] = conn_str
        cache_obj: Dict[str, Any] = {}
        if prov.get("from_disk_cache") is True:
            cache_obj["_fromDiskCache"] = True
        if prov.get("from_prefetch_cache") is True:
            cache_obj["_fromPrefetchCache"] = True
        if cache_obj:
            entry["cache"] = cache_obj
        protocol = prov.get("protocol")
        if isinstance(protocol, str) and protocol:
            entry["_protocol"] = protocol
        from_sw = prov.get("from_service_worker")
        if isinstance(from_sw, bool):
            entry["_fromServiceWorker"] = from_sw
    return entry


def build_har_dict(
    capture_dir: str,
    *,
    include_bodies: bool = True,
    max_body_bytes: int = 5 * 1024 * 1024,
) -> Dict[str, Any]:
    """Build a HAR 1.2 dictionary from a v1/v2/v3 capture directory (read-only)."""
    loader = RecordingLoader(capture_dir)
    # Validate session.json & schema_version (raises RecordingCorruption / FileNotFoundError)
    loader.session_info()

    pages = _build_pages(loader)
    entries = [
        _build_entry(
            loader,
            txn,
            include_bodies=include_bodies,
            max_body_bytes=max_body_bytes,
        )
        for txn in loader.iter_transactions()
    ]
    ws_messages = list(loader.iter_websocket_events())

    log: Dict[str, Any] = {
        "version": "1.2",
        "creator": {
            "name": "Browser Recorder",
            "version": "2.0",
        },
        "pages": pages,
        "entries": entries,
    }
    if ws_messages:
        log["_webSocketMessages"] = ws_messages
    return {"log": log}


def export_capture_to_har(
    capture_dir: str,
    output_path: str,
    *,
    include_bodies: bool = True,
    max_body_bytes: int = 5 * 1024 * 1024,
) -> Dict[str, Any]:
    """Export a capture directory to a HAR 1.2 file atomically without mutating the source."""
    har = build_har_dict(
        capture_dir,
        include_bodies=include_bodies,
        max_body_bytes=max_body_bytes,
    )
    out_abs = os.path.abspath(output_path)
    out_dir = os.path.dirname(out_abs)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    tmp_path = out_abs + ".tmp"
    encoded = json.dumps(har, indent=2, ensure_ascii=False).encode("utf-8")
    try:
        with open(tmp_path, "wb") as fh:
            fh.write(encoded)
        os.replace(tmp_path, out_abs)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        raise
    return {
        "output_path": out_abs,
        "entries": len(har["log"]["entries"]),
        "pages": len(har["log"]["pages"]),
        "websocket_events": len(har["log"].get("_webSocketMessages", [])),
        "bytes_written": len(encoded),
    }
