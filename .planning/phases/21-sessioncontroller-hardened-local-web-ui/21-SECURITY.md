---
phase: "21"
slug: "sessioncontroller-hardened-local-web-ui"
status: verified
threats_open: 0
asvs_level: 1
created: "2026-12-25"
---

# Phase 21 — Security

> Per-phase security contract: threat register, accepted risks, and audit trail.

---

## Trust Boundaries

| Boundary | Description | Data Crossing |
|----------|-------------|---------------|
| `PersistenceWorker` → `SessionController` | Worker finalization callback & event pump | Metadata-only txn dicts (zero raw `post_data`) |
| Network / local process → `LocalWebUIServer` | Untrusted loopback HTTP clients, DNS-rebinding pages, cross-origin tabs | HTTP headers, JSON bodies, SSE streams |
| Client query / JSON → `CaptureInspector` / `open-folder` / `export-har` | Operator/attacker-controlled filenames, paths, settings patches | Relative artifact paths, stream names, config patches |
| High-rate capture events → `SSEHub` → HTTP socket | Slow or disconnected browser tabs | Queued SSE frames |
| Launcher → OS Chrome/Edge binary | Subprocess invocation on Windows/macOS/Linux | Launch URL fragment, temp UI profile dir |
| Captured untrusted content → browser SPA DOM | Unredacted URLs, headers, cookies, tokens, JSON/HTML bodies, console messages | Untrusted remote HTTP data rendered on UI origin |
| Browser `#token=` → `/api/auth` → `localStorage` | Bootstrap auth secret & theme preference | Per-launch auth token, session cookie, `br_theme` |

---

## Threat Register

| Threat ID | Category | Component | Severity | Disposition | Mitigation | Status |
|-----------|----------|-----------|----------|-------------|------------|--------|
| T-21-01 | Denial of Service | `InspectorRingBuffer.upsert` (`session_controller.py`) | high | mitigate | `maxlen=2000` OrderedDict eviction; strips raw `post_data` bytes on ingress (`session_controller.py:245-405`). Verified in `test_session_controller.py`. | closed |
| T-21-02 | Denial of Service | `PersistenceWorker._execute_task` (`persistence_worker.py`) | medium | mitigate | Invokes `on_txn_finalized` strictly outside `self._cond` with metadata-only dict wrapped in `try/except Exception` (`persistence_worker.py:471-493`). Verified in `test_session_controller.py`. | closed |
| T-21-03 | Tampering | `SessionController.update_settings` (`session_controller.py`) | medium | mitigate | Raises `SessionBusyError` during active/stopping/resetting states and isolates `self.cfg` via `dataclasses.replace(..., headless=False)` (`session_controller.py:638,908,940`). Verified in `test_session_controller.py`. | closed |
| T-21-04 | Spoofing | `LocalWebUIServer` (`web_ui/server.py`) | high | mitigate | Binds strictly to `127.0.0.1` with `allow_reuse_address = False`, `daemon_threads = True`, `request_queue_size = 64`; rejects non-exact `Host` with `421` (`web_ui/server.py:271,754-756`). Verified in `test_web_ui_security.py`. | closed |
| T-21-05 | Information Disclosure | `SecurityPolicy` auth (`web_ui/security.py`) | high | mitigate | Per-launch `secrets.token_urlsafe(32)` delivered in `#token=`, exchanged via `POST /api/auth` (`hmac.compare_digest`) for `HttpOnly; SameSite=Strict; Path=/` cookie; rejects `?token=` auth; suppresses `log_message()` (`web_ui/security.py:119-154`, `web_ui/server.py:221`). Verified in `test_web_ui_security.py`. | closed |
| T-21-06 | Tampering | Mutation CSRF guard (`web_ui/security.py`) | high | mitigate | Enforces exact `Origin == http://127.0.0.1:<port>`, rejects non-`same-origin` `Sec-Fetch-Site`, requires `Content-Type: application/json` on mutations (`403`). Verified in `test_web_ui_security.py`. | closed |
| T-21-07 | Information Disclosure | `CaptureInspector` & `open-folder` (`web_ui/inspector.py`, `web_ui/security.py`) | high | mitigate | Uses `RecordingLoader.resolve_path()` + `ALLOWED_ARTIFACT_SUBDIRS` + 14-stream allowlist; `1 MiB` preview cap; rejects client `"path"` on `open-folder` (`400`); `Content-Disposition: attachment` on active non-raster MIME types; sanitizes HAR filenames via `sanitize_filename_component()`. Verified in `test_web_ui_security.py` & `test_web_ui_api.py`. | closed |
| T-21-08 | Denial of Service | `SSEHub` & `validate_settings_patch` (`web_ui/sse.py`, `web_ui/server.py`) | medium | mitigate | `Queue(maxsize=512)` drop-oldest + `resync` sentinel, zero locks across socket I/O, 15s keepalive; `1 MiB` JSON body limit; strict 51-field validation (`400`) and `409` while recording. Verified in `test_web_ui_api.py`. | closed |
| T-21-09 | Elevation of Privilege | `launch_app_window` & `open_directory_in_os` (`web_ui/launcher.py`, `web_ui/security.py`) | high | mitigate | Invokes subprocesses strictly with argv lists and `shell=False` (or `os.startfile` on `win32`); uses dedicated `br_ui_profile_*` temp dir. Verified in `test_web_ui_launcher.py`. | closed |
| T-21-10 | Elevation of Privilege | `views.js` / `inspector.js` unredacted rendering | critical | mitigate | Zero HTML injection sinks (`document.createElement` + `textContent` + `<span>` JSON tokens only); `<iframe sandbox="">` blocks HTML preview scripts. Verified live in Playwright Chromium (`test_web_ui_integration.py` — sandbox block message explicitly asserted, `window.__xss` and `window.__html_xss` remain `undefined`). | closed |
| T-21-11 | Information Disclosure | `app.js` auth bootstrap & `index.html` | high | mitigate | Strips `#token=` immediately via `history.replaceState(null, "", "/")` before `/api/auth`; zero external CDNs or inline scripts (`script-src 'self'` CSP with external `theme-init.js`). Verified in `test_web_ui_integration.py` (zero CSP violations). | closed |
| T-21-12 | Denial of Service | `views.js` live table & `main.py` startup | low | mitigate | Caps Network table at 2,000 rows matching `InspectorRingBuffer` with eviction indicator; falls back cleanly to Tkinter `gui.AppGUI` on auto-port `OSError`. Verified in `test_main_entrypoint.py`. | closed |
| T-21-SC | Tampering | Supply chain (pip / npm) | high | mitigate | Zero new Python or JS runtime dependencies added; `requirements.txt`, `requirements.lock`, `requirements-dev.txt`, and `pyproject.toml` untouched. | closed |

---

## Accepted Risks Log

No accepted risks.

---

## Security Audit Trail

| Audit Date | Threats Total | Closed | Open | Run By |
|------------|---------------|--------|------|--------|
| 2026-12-25 | 13 | 13 | 0 | Antigravity (ASVS L1 artifact + code verification) |

---

## Sign-Off

- [x] All threats have a disposition (mitigate / accept / transfer)
- [x] Accepted risks documented in Accepted Risks Log (none)
- [x] `threats_open: 0` confirmed
- [x] `status: verified` set in frontmatter

**Approval:** verified 2026-12-25
