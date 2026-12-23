import mimetypes
import os
import re
from typing import Optional
from urllib.parse import urlparse


_SAFE_EXT_RE = re.compile(r"^\.[a-z0-9]{1,9}$")
_WIN_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)


def _sanitize_extension(ext: Optional[str]) -> Optional[str]:
    if not ext or not isinstance(ext, str):
        return None
    # Intentionally do NOT call .strip() so whitespace/CRLF suffixes are rejected.
    cleaned = ext.lower()
    if _SAFE_EXT_RE.fullmatch(cleaned):
        return cleaned
    return None


def sanitize_filename_component(value: str, fallback: str = "item", max_len: int = 80) -> str:
    if not isinstance(value, str):
        return fallback
    cleaned = value.strip(" .")
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", cleaned)
    cleaned = cleaned.strip(" .")
    if not cleaned or cleaned in (".", ".."):
        return fallback
    stem = cleaned.split(".", 1)[0].upper()
    if stem in _WIN_RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    cleaned = cleaned[:max_len].strip(" .")
    if not cleaned or cleaned in (".", ".."):
        return fallback
    return cleaned

def determine_extension(url: str, content_type: str, resource_type: str) -> str:
    if content_type:
        mime = content_type.split(';')[0].strip().lower()
        if mime in ['application/javascript', 'text/javascript', 'application/x-javascript']:
            return '.js'
        if mime in ['application/json', 'application/ld+json']:
            return '.json'
        if mime == 'text/html':
            return '.html'
        if mime == 'text/css':
            return '.css'
        
        mime_ext_map = {
            'image/png': '.png',
            'image/jpeg': '.jpeg',
            'image/webp': '.webp',
            'image/gif': '.gif',
            'image/svg+xml': '.svg',
            'image/avif': '.avif',
            'image/bmp': '.bmp',
            'image/x-icon': '.ico',
            'font/woff2': '.woff2',
            'font/woff': '.woff',
            'font/ttf': '.ttf',
            'font/otf': '.otf',
            'font/collection': '.ttc',
            'application/font-woff': '.woff',
            'application/vnd.ms-fontobject': '.eot',
            'video/mp4': '.mp4',
            'video/webm': '.webm',
            'audio/mpeg': '.mp3',
            'audio/ogg': '.ogg',
            'application/wasm': '.wasm',
            'application/manifest+json': '.webmanifest',
            'application/xml': '.xml',
            'text/xml': '.xml',
            'application/pdf': '.pdf'
        }
        if mime in mime_ext_map:
            return mime_ext_map[mime]
            
        ext = mimetypes.guess_extension(mime)
        if ext:
            if ext == '.jpe':
                ext = '.jpg'
            safe_ext = _sanitize_extension(ext)
            if safe_ext:
                return safe_ext
            
    parsed = urlparse(url)
    path = parsed.path
    raw_ext = os.path.splitext(path)[1]
    safe_ext = _sanitize_extension(raw_ext)
    if safe_ext:
        return safe_ext
            
    if resource_type == 'document': return '.html'
    if resource_type == 'script': return '.js'
    if resource_type == 'stylesheet': return '.css'
    if resource_type == 'image': return '.png'
    if resource_type == 'font': return '.woff2'
    if resource_type == 'media': return '.mp4'
    if resource_type == 'manifest': return '.webmanifest'
    if resource_type == 'fetch' or resource_type == 'xhr': return '.json' # Rough fallback
    
    return '.bin'
