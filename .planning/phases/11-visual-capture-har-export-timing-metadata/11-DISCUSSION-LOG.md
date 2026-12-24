# Phase 11: Visual Capture, HAR Export & Timing Metadata — Discussion Log

**Date:** 2026-12-24
**Mode:** Interactive discuss-phase

## Areas Selected
1. Screenshot modes, format & caps (`VIS-01`)
2. HAR 1.2 exporter CLI (`VIS-02`)
3. Timing waterfall collection (`VIS-03`)
4. Environment metadata & TLS `securityDetails` (`VIS-04`)

## Questions & Selections

### 1. Screenshots
- **Options:** JPEG q=80 default, bounded (Recommended) / PNG lossless default / Higher cap JPEG
- **Selected:** `screenshot_mode='off'`, `screenshot_format='jpeg'` (quality `80`, `png` supported), `screenshot_interval_ms=2000`, `max_screenshots=100`, `max_screenshot_bytes=50 MB`, viewport-only.

### 2. HAR 1.2 Exporter CLI
- **Options:** Include bodies by default, 5 MB cap (Recommended) / Metadata-only default / Strict HAR 1.2 only
- **Selected:** `export_har_cli.py` + `har_exporter.py` reusing `RecordingLoader` (v1/v2/v3 compat), inline bodies up to `5 MB`/body (`--no-bodies` to skip), `_webSocketMessages` extension, exit codes `0`/`1`/`2`.

### 3. Timing Waterfalls
- **Options:** Deduped on load & Stop (Recommended) / Load-only / Higher 2,000 cap
- **Selected:** Capture Navigation & Resource Timing on `load` & Stop, deduped per page by `(entryType, name, startTime)`, max `500` entries/snapshot into `timing.jsonl`.

### 4. Environment Metadata & TLS `securityDetails`
- **Options:** `session.json['environment']` + optional `TransactionState.tls_security_details` (Recommended) / Separate metadata stream
- **Selected:** Capture `viewport`, `devicePixelRatio`, `userAgent`, `locale`, `timezone` into `session.json['environment']`; attach CDP `response.securityDetails` onto `TransactionState.tls_security_details` (`None` for HTTP).

## Deferred Ideas
None.
