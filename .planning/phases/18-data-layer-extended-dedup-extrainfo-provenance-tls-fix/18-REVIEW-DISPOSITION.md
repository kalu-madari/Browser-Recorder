---
phase: 18
review: 18-REVIEW.md
updated: 2026-12-25T12:13:30Z
open: 7
fixed: 0
skipped: 0
deferred: 0
---

# Phase 18 Code Review Disposition

| ID | Severity | Status | Source |
|----|----------|--------|--------|
| WR-01 | warning | open | 18-REVIEW.md — Unbounded growth of `_cdp_extra_req_cursor` / `_cdp_extra_resp_cursor` and unpurged `(request_id, *)` entries in `_pending_extra_*` |
| WR-02 | warning | open | 18-REVIEW.md — `StorageManager.lock` held across disk I/O when `enable_dedup=True` (matches existing `save_resource` pattern) |
| WR-03 | warning | open | 18-REVIEW.md — Redirect hop archiving drops `extra_request_*`, `extra_response_headers_text`, and non-`set_cookie_list` metadata |
| IN-01 | info | open | 18-REVIEW.md — `_resolve_dedup_hit()` checks `os.path.islink()` only on the leaf path |
| IN-02 | info | open | 18-REVIEW.md — `save_stream_artifact()` relies on callers to cap byte size before hashing |
| IN-03 | info | open | 18-REVIEW.md — Provenance and `extraInfo` copy block duplicated 7 times in `network_recorder.py` |
| IN-04 | info | open | 18-REVIEW.md — Non-redirect overwrite in `attach_cdp_request()` does not evict prior timing fingerprint; `_on_cdp_request()` reads `pending_cdp` off-lock |
