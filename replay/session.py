"""
replay/session.py — Replay session controller.

The ReplaySession orchestrates:
    1. Loading the recording via RecordingLoader.
    2. Building the RequestMatcher from the recorded transactions.
    3. Launching a Playwright browser + context in Strict Mock Mode.
    4. Installing the network interceptor BEFORE any page is created.
    5. Creating the initial page and navigating to the first recorded URL.
    6. Running through the recorded navigation sequence.
    7. Collecting mismatches and producing a final report.

Strict Mock Mode
----------------
In Strict Mock Mode the catch-all route `**/*` is installed on the browser
context before any page is opened.  This means:
    - Every request passes through NetworkInterceptor.handle_route.
    - Unexpected requests raise UnexpectedRequest and are blocked.
    - The real network is never contacted for application traffic.
    - Browser-internal URLs (chrome://, data:, etc.) are allowed through
      automatically.

This is the ONLY mode exposed in Phase 1.
"""

from __future__ import annotations

import logging
import re
from typing import List, Optional

from replay.coordinator import SequenceCoordinator
from replay.errors import (
    MissingPage,
    RecordingCorruption,
    ReplayFatal,
    ReplayWarning,
    UnsupportedReplayFeature,
)
from replay.loader import RecordingLoader
from replay.matcher import RequestMatcher
from replay.network import NetworkInterceptor
from replay.pages import PageManager
from replay.state import (
    DialogReplayer,
    build_storage_init_script,
    normalize_cookie_for_playwright,
    partition_sse_events,
    select_earliest_storage_snapshots,
)

logger = logging.getLogger(__name__)

# v2.0 optional stream classification (D-03 split verdict policy):
# - Observational streams emit informational ReplayWarning entries and do not fail
#   strict HTTP replay.
# - Behavioral / network / state streams emit UnsupportedReplayFeature under the
#   same strict/non-strict honesty policy as websocket/interactions/mutations/downloads.
_OBSERVATIONAL_V2_STREAMS = (
    ("console events", "console.jsonl"),
    ("timing metrics", "timing.jsonl"),
    ("screenshots", "screenshots.jsonl"),
    ("screencast frames", "screencast.jsonl"),
)
_BEHAVIORAL_V2_STREAMS = (
    ("SSE events", "sse.jsonl"),
    ("WebRTC events", "webrtc.jsonl"),
    ("cross-context messaging", "messaging.jsonl"),
    ("web storage", "web_storage.jsonl"),
    ("IndexedDB snapshots", "indexeddb.jsonl"),
    ("Cache Storage snapshots", "cache_storage.jsonl"),
    ("live cookie changes", "cookies.jsonl"),
    ("dialogs", "dialogs.jsonl"),
    ("worker events", "workers.jsonl"),
)


def _count_optional(iterator) -> int:
    """Stream an optional manifest iterator and return its record count."""
    count = 0
    for _ in iterator:
        count += 1
    return count


class ReplaySession:
    """Controls one complete replay session.

    Parameters
    ----------
    capture_dir:          Path to the recording session directory.
    headless:             Whether to run the browser headlessly.
    strict:               If True (default), unexpected requests and gaps are fatal.
    ignore_https_errors:  Whether to ignore TLS errors on the browser context
                          (default: False).
    """

    def __init__(
        self,
        capture_dir: str,
        *,
        headless: bool = True,
        strict: bool = True,
        ignore_https_errors: bool = False,
        seed_storage: bool = False,
        replay_sse: bool = False,
        replay_dialogs: bool = False,
    ):
        self.capture_dir = capture_dir
        self.headless = headless
        self.strict = strict
        self.ignore_https_errors = ignore_https_errors
        self.seed_storage = seed_storage
        self.replay_sse = replay_sse
        self.replay_dialogs = replay_dialogs

        # Sub-components
        self.loader = RecordingLoader(capture_dir)
        self.matcher = RequestMatcher(loader=self.loader)
        self.page_manager = PageManager()
        self.coordinator = SequenceCoordinator()
        self.interceptor: Optional[NetworkInterceptor] = None

        # Mismatch collection
        self._fatal_mismatches: List[ReplayFatal] = []
        self._warnings: List[ReplayWarning] = []
        self._unsupported_features: List[ReplayWarning] = []
        self._blocked_ws_urls: set[str] = set()

        # Opt-in replay expansion state (Phase 15)
        self._storage_snapshots: dict[str, dict[str, dict[str, str]]] = {}
        self._storage_truncated_origins: List[str] = []
        self._sse_by_seq: dict[int, List[dict]] = {}
        self._uncorrelated_sse_count: int = 0
        self._dialog_replayer = None

        # Cached navigation records from single-pass recording load
        self._nav_records: List[dict] = []

        # Playwright handles (set during run())
        self._playwright = None
        self._browser = None
        self._context = None
        self._initial_page = None

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #

    def run(self) -> "ReplayResult":
        """Execute the full replay session and return a result summary."""
        try:
            self._load_recording()
            self._launch_browser()
            self._install_network_interceptor()
            self._seed_initial_state()
            self._replay_navigations()
        except ReplayFatal as exc:
            self._fatal_mismatches.append(exc)
            logger.error("Fatal replay error: %s", exc)
        finally:
            self._shutdown()

        self._finalize_expansion_honesty()

        for trunc in self.loader.truncated_files:
            msg = (
                f"Truncated final JSONL record in {trunc['label']} "
                f"(line {trunc['lineno']})"
            )
            if self.strict:
                self._fatal_mismatches.append(RecordingCorruption(msg, **trunc))
            else:
                self._warn(ReplayWarning(msg, **trunc))

        return ReplayResult(
            capture_dir=self.capture_dir,
            fatal_mismatches=list(self._fatal_mismatches),
            warnings=list(self._warnings),
            fulfilled_count=self.interceptor.fulfilled_count if self.interceptor else 0,
            aborted_count=self.interceptor.aborted_count if self.interceptor else 0,
            pending_transactions=self.matcher.all_pending(),
            strict=self.strict,
            unsupported_features=list(self._unsupported_features),
            truncated_files=list(self.loader.truncated_files),
        )

    # ------------------------------------------------------------------ #
    # Phase steps
    # ------------------------------------------------------------------ #

    def _load_recording(self) -> None:
        """Parse and validate the recording, populate the matcher and coordinator."""
        logger.info("Loading recording: %s", self.capture_dir)

        session = self.loader.session_info()
        logger.info(
            "Session: %s  browser=%s",
            session.get("session_id"),
            session.get("browser"),
        )
        if self.loader.schema_warning:
            self._warn(ReplayWarning(self.loader.schema_warning))

        sequences: List[int] = []
        seen_pages: List[str] = []
        seen_pages_set: set[str] = set()

        def _ingest(txn_iter):
            for txn in txn_iter:
                sequences.append(txn["sequence"])
                pid = txn.get("page_id")
                if pid and pid not in seen_pages_set:
                    seen_pages_set.add(pid)
                    seen_pages.append(pid)
                yield txn

        self.matcher.load_transactions(_ingest(self.loader.iter_transactions()))
        self.coordinator.load_sequences(sequences)
        self._nav_records = list(self.loader.iter_navigations())
        self.page_manager.set_discovered_page_ids(seen_pages, self._nav_records)

        for label, iterator in (
            ("websocket events", self.loader.iter_websocket_events()),
            ("interactions", self.loader.iter_interactions()),
            ("mutations", self.loader.iter_mutations()),
            ("downloads", self.loader.iter_downloads()),
        ):
            count = _count_optional(iterator)
            if count > 0:
                self._unsupported(
                    UnsupportedReplayFeature(
                        f"Recorded {label} ({count}) are not replayed in Strict Mock Mode",
                        feature=label,
                        count=count,
                    )
                )

        # Observational v2.0 streams: warn honestly without failing strict HTTP replay.
        for label, filename in _OBSERVATIONAL_V2_STREAMS:
            count = _count_optional(
                self.loader.iter_optional_jsonl(filename, label=label)
            )
            if count > 0:
                self._warn(
                    ReplayWarning(
                        f"Recorded {label} ({count}) are observational and not replayed in Strict Mock Mode",
                        feature=label,
                        count=count,
                    )
                )

        # Behavioral / network / state v2.0 streams: flag as UnsupportedReplayFeature.
        # Note: capabilities["workers"] == "supported" without recorded workers.jsonl rows
        # does NOT fail replay (avoids false positives when a page created zero workers).
        for label, filename in _BEHAVIORAL_V2_STREAMS:
            if filename == "dialogs.jsonl" and self.replay_dialogs:
                replayer = DialogReplayer(
                    strict=self.strict,
                    on_warning=self._warn,
                    on_fatal=self._on_mismatch,
                )
                loaded_dialogs = replayer.load(
                    self.loader.iter_optional_jsonl(filename, label=label)
                )
                self._dialog_replayer = replayer
                logger.info("Loaded %d recorded dialog(s) from %s", loaded_dialogs, filename)
                continue

            if filename == "sse.jsonl" and self.replay_sse:
                self._sse_by_seq, self._uncorrelated_sse_count = partition_sse_events(
                    self.loader.iter_optional_jsonl(filename, label=label)
                )
                logger.info(
                    "Loaded %d correlated SSE sequence(s), %d uncorrelated row(s) from %s",
                    len(self._sse_by_seq),
                    self._uncorrelated_sse_count,
                    filename,
                )
                continue

            if filename == "web_storage.jsonl" and self.seed_storage:
                snapshots, truncated_origins, total_rows = (
                    select_earliest_storage_snapshots(
                        self.loader.iter_optional_jsonl(filename, label=label)
                    )
                )
                if snapshots:
                    self._storage_snapshots = snapshots
                    self._storage_truncated_origins = truncated_origins
                    logger.info(
                        "Loaded %d seedable web storage origin snapshot(s) from %s",
                        len(snapshots),
                        filename,
                    )
                elif total_rows > 0:
                    self._unsupported(
                        UnsupportedReplayFeature(
                            f"Recorded {label} ({total_rows}) contain no seedable snapshots and are not replayed in Strict Mock Mode",
                            feature=label,
                            count=total_rows,
                        )
                    )
                continue

            count = _count_optional(
                self.loader.iter_optional_jsonl(filename, label=label)
            )
            if count > 0:
                self._unsupported(
                    UnsupportedReplayFeature(
                        f"Recorded {label} ({count}) are not replayed in Strict Mock Mode",
                        feature=label,
                        count=count,
                    )
                )

        logger.info(
            "Loaded %d sequences, %d page_ids",
            len(sequences),
            len(self.page_manager.all_recorded_page_ids),
        )

    def _launch_browser(self) -> None:
        """Start Playwright browser and create a context."""
        from playwright.sync_api import sync_playwright

        self._playwright = sync_playwright().start()
        launch_kwargs = {"headless": self.headless}
        if self.strict:
            # Defense-in-depth network blackhole: Playwright's route_web_socket
            # does not intercept WebSockets opened inside blob Web Workers in
            # Chromium/Playwright 1.65.2. Routing unintercepted traffic to a
            # non-listening loopback port (including loopback via <-loopback>)
            # guarantees zero outbound TCP packets without affecting
            # route.fulfill() or mocked https:// with ignore_https_errors=False.
            launch_kwargs["args"] = [
                "--proxy-server=http://127.0.0.1:1",
                "--proxy-bypass-list=<-loopback>",
            ]
        self._browser = self._playwright.chromium.launch(**launch_kwargs)
        self._context = self._browser.new_context(
            ignore_https_errors=self.ignore_https_errors,
            service_workers="block",
        )
        logger.info(
            "Browser launched (headless=%s, ignore_https_errors=%s, service_workers=block, proxy_blackhole=%s)",
            self.headless,
            self.ignore_https_errors,
            self.strict,
        )

    def _install_network_interceptor(self) -> None:
        """Install the catch-all HTTP and WebSocket routes on the browser context.

        MUST be called before any page is created to guarantee coverage.
        """
        self.interceptor = NetworkInterceptor(
            loader=self.loader,
            matcher=self.matcher,
            page_manager=self.page_manager,
            on_mismatch=self._on_mismatch,
            strict=self.strict,
            coordinator=self.coordinator,
            sse_events=self._sse_by_seq if self.replay_sse else None,
            on_warning=self._warn,
        )

        def _on_new_page(page) -> None:
            page.on("websocket", self._on_page_websocket)
            if self.replay_dialogs:
                page.on("dialog", self._on_dialog)

        self._context.on("page", _on_new_page)
        self._context.route_web_socket(
            re.compile(r"^wss?://", re.IGNORECASE),
            self._handle_websocket_route,
        )
        self._context.route(
            "**/*",
            lambda route, request: self.interceptor.handle_route(route, request),
        )
        logger.info("Strict Mock Mode: HTTP + WebSocket interceptors installed")

    def _seed_initial_state(self) -> None:
        """Seed earliest Web Storage snapshots and context_cookies when opted in."""
        if not self.seed_storage:
            return

        for origin in self._storage_truncated_origins:
            self._warn(
                ReplayWarning(
                    f"Seeded web storage snapshot for origin {origin!r} was truncated during capture",
                    feature="web storage",
                    origin=origin,
                )
            )

        if self._storage_snapshots:
            init_script = build_storage_init_script(self._storage_snapshots)
            self._context.add_init_script(init_script)
            logger.info(
                "Installed web storage init script for %d origin(s)",
                len(self._storage_snapshots),
            )

        raw_cookies = self.loader.session_info().get("context_cookies") or []
        if not isinstance(raw_cookies, list):
            self._warn(
                ReplayWarning(
                    "session.json context_cookies is not a list; skipping cookie seeding",
                    feature="context_cookies",
                )
            )
            return

        seeded_cookies = 0
        for idx, raw_cookie in enumerate(raw_cookies):
            normalized = normalize_cookie_for_playwright(raw_cookie)
            if normalized is None:
                cookie_name = (
                    raw_cookie.get("name") if isinstance(raw_cookie, dict) else None
                )
                self._warn(
                    ReplayWarning(
                        f"Skipped invalid cookie at index {idx} (name={cookie_name!r}) during replay seeding",
                        feature="context_cookies",
                        index=idx,
                    )
                )
                continue
            try:
                self._context.add_cookies([normalized])
                seeded_cookies += 1
            except Exception as exc:
                self._warn(
                    ReplayWarning(
                        f"Skipped cookie {normalized.get('name')!r} during replay seeding: {exc}",
                        feature="context_cookies",
                        name=normalized.get("name"),
                        detail=str(exc),
                    )
                )

        logger.info("Seeded %d/%d cookie(s) from context_cookies", seeded_cookies, len(raw_cookies))

    def _record_blocked_websocket(self, url: str, *, source: str) -> None:
        """Record a live WebSocket attempt blocked/observed during replay."""
        self._blocked_ws_urls.add(url)
        err = UnsupportedReplayFeature(
            f"Blocked live WebSocket connection ({source}): {url}",
            url=url,
            source=source,
            feature="websocket_live",
        )
        self._unsupported(err)
        if self.strict:
            self._on_mismatch(
                ReplayFatal(
                    f"WebSocket connection blocked in strict offline replay ({source}): {url}",
                    url=url,
                    source=source,
                )
            )

    def _handle_websocket_route(self, ws_route) -> None:
        """Block every live WebSocket connection without contacting the server."""
        url = getattr(ws_route, "url", "")
        try:
            ws_route.close(code=1008, reason="Blocked by strict offline replay")
        except Exception as exc:
            logger.debug("ws_route.close error: %s", exc)
        self._record_blocked_websocket(url, source="route_web_socket")

    def _on_dialog(self, dialog) -> None:
        """Delegate live Playwright dialog events to DialogReplayer safely."""
        if self._dialog_replayer is None:
            return
        try:
            self._dialog_replayer.handle_dialog(dialog)
        except Exception as exc:
            try:
                dialog.dismiss()
            except Exception:
                pass
            msg = f"Unexpected error in dialog handler: {exc}"
            if self.strict:
                self._on_mismatch(ReplayFatal(msg, detail=str(exc)))
            else:
                self._warn(ReplayWarning(msg, detail=str(exc)))

    def _finalize_expansion_honesty(self) -> None:
        """Report any uncorrelated or unconsumed SSE/dialog entries honestly."""
        if self.replay_sse:
            consumed = (
                self.interceptor.consumed_sse_sequences
                if self.interceptor is not None
                else set()
            )
            unconsumed = sorted(set(self._sse_by_seq.keys()) - consumed)
            if self._uncorrelated_sse_count > 0:
                self._unsupported(
                    UnsupportedReplayFeature(
                        f"Recorded SSE events ({self._uncorrelated_sse_count}) without transaction_sequence cannot be replayed in Strict Mock Mode",
                        feature="SSE events",
                        count=self._uncorrelated_sse_count,
                    )
                )
            if unconsumed:
                self._unsupported(
                    UnsupportedReplayFeature(
                        f"Recorded SSE event sequence(s) ({len(unconsumed)}) were not consumed during replay",
                        feature="SSE events",
                        count=len(unconsumed),
                        sequences=unconsumed,
                    )
                )

        if self.replay_dialogs and self._dialog_replayer is not None:
            unconsumed_dialogs = self._dialog_replayer.unconsumed_count
            if unconsumed_dialogs > 0:
                self._unsupported(
                    UnsupportedReplayFeature(
                        f"Recorded dialogs ({unconsumed_dialogs}) were not consumed during replay",
                        feature="dialogs",
                        count=unconsumed_dialogs,
                    )
                )
            unresolved_dialogs = self._dialog_replayer.unresolved_count
            if unresolved_dialogs > 0:
                self._unsupported(
                    UnsupportedReplayFeature(
                        f"Recorded dialogs ({unresolved_dialogs}) had unresolved error/unknown_open_at_close actions",
                        feature="dialogs",
                        count=unresolved_dialogs,
                    )
                )

    def _on_page_websocket(self, ws) -> None:
        """Catch WebSocket attempts that bypass route_web_socket (e.g. blob Workers)."""
        url = getattr(ws, "url", "")
        if url in self._blocked_ws_urls:
            return
        self._record_blocked_websocket(url, source="page_websocket_event")

    def _replay_navigations(self) -> None:
        """Replay the navigation history in recorded order."""
        # Determine initial page and URL from cached navigation records
        nav_records = self._nav_records
        if not nav_records:
            self._unsupported(
                UnsupportedReplayFeature(
                    "No navigation records found — zero-nav session cannot pass strict replay",
                    feature="zero_nav",
                )
            )
            return

        # Group navigations by page_id, process in sequence order
        # (navigation.jsonl is already in recorded order)
        recorded_page_ids = self.page_manager.all_recorded_page_ids
        if not recorded_page_ids:
            self._unsupported(
                UnsupportedReplayFeature(
                    "No page_ids found in recording",
                    feature="no_pages",
                )
            )
            return

        primary_page_id = recorded_page_ids[0]

        # Open the initial page
        self._initial_page = self._context.new_page()
        try:
            self.page_manager.register_page(primary_page_id, self._initial_page)
        except Exception as exc:
            self._on_mismatch(ReplayFatal(f"Cannot register initial page: {exc}"))
            return

        # Navigate through each navigation record for the primary page
        real_nav_count = 0
        for nav in nav_records:
            pid = nav.get("page_id")
            to_url = nav.get("to_url", "")

            if pid != primary_page_id:
                # Multi-page / popup replay is not supported in Strict Mock Mode
                self._unsupported(UnsupportedReplayFeature(
                    f"Popup/secondary page replay not yet implemented "
                    f"(page_id={pid!r})",
                    page_id=pid,
                    url=to_url,
                    feature="secondary_page",
                ))
                continue

            if not to_url or to_url in ("about:blank", ""):
                continue

            real_nav_count += 1
            try:
                page = self.page_manager.get_page(pid)
                logger.info("Navigating page %s → %s", pid, to_url)
                page.goto(to_url, wait_until="domcontentloaded", timeout=15_000)
            except MissingPage as exc:
                self._on_mismatch(exc)
                break
            except Exception as exc:
                logger.warning("Navigation to %s raised: %s", to_url, exc)
                self._unsupported(UnsupportedReplayFeature(
                    f"Navigation error: {exc}",
                    url=to_url,
                    page_id=pid,
                    feature="navigation_error",
                ))

        if real_nav_count == 0:
            self._unsupported(
                UnsupportedReplayFeature(
                    "Only blank/empty navigation records found — zero-nav session cannot pass strict replay",
                    feature="zero_nav",
                )
            )

    # ------------------------------------------------------------------ #
    # Mismatch handling
    # ------------------------------------------------------------------ #

    def _on_mismatch(self, exc: ReplayFatal) -> None:
        """Collect a fatal mismatch. Called from within route handlers."""
        self._fatal_mismatches.append(exc)
        logger.error("[REPLAY FATAL] %s", exc)

    def _warn(self, exc: ReplayWarning) -> None:
        self._warnings.append(exc)
        logger.warning("[REPLAY WARN] %s", exc)

    def _unsupported(self, exc: UnsupportedReplayFeature) -> None:
        self._unsupported_features.append(exc)
        self._warnings.append(exc)
        logger.warning("[REPLAY UNSUPPORTED] %s", exc)

    # ------------------------------------------------------------------ #
    # Shutdown
    # ------------------------------------------------------------------ #

    def _shutdown(self) -> None:
        try:
            if self._context:
                self._context.close()
        except Exception as exc:
            logger.debug("Context close error (ignored): %s", exc)
        try:
            if self._browser:
                self._browser.close()
        except Exception as exc:
            logger.debug("Browser close error (ignored): %s", exc)
        try:
            if self._playwright:
                self._playwright.stop()
        except Exception as exc:
            logger.debug("Playwright stop error (ignored): %s", exc)
        logger.info("Replay session shut down")


# ---------------------------------------------------------------------------
# Result
# ---------------------------------------------------------------------------

class ReplayResult:
    """Summary of a completed replay session."""

    def __init__(
        self,
        capture_dir: str,
        fatal_mismatches: List[ReplayFatal],
        warnings: List[ReplayWarning],
        fulfilled_count: int,
        aborted_count: int,
        pending_transactions: List[dict],
        *,
        strict: bool = True,
        unsupported_features: Optional[List[ReplayWarning]] = None,
        truncated_files: Optional[List[dict]] = None,
    ):
        self.capture_dir = capture_dir
        self.fatal_mismatches = fatal_mismatches
        self.warnings = warnings
        self.fulfilled_count = fulfilled_count
        self.aborted_count = aborted_count
        self.pending_transactions = pending_transactions
        self.strict = strict
        self.unsupported_features = list(unsupported_features or [])
        self.truncated_files = list(truncated_files or [])

    @property
    def verdict(self) -> str:
        """Return honest replay verdict: PASS, PARTIAL, or FAIL."""
        if self.fatal_mismatches:
            return "FAIL"
        has_gaps = bool(
            self.pending_transactions
            or self.unsupported_features
            or self.truncated_files
        )
        if has_gaps:
            return "FAIL" if self.strict else "PARTIAL"
        return "PASS"

    @property
    def success(self) -> bool:
        return self.verdict == "PASS"

    def __str__(self) -> str:
        lines = [
            f"ReplayResult: {self.verdict}",
            f"  Fulfilled:   {self.fulfilled_count}",
            f"  Aborted:     {self.aborted_count}",
            f"  Pending:     {len(self.pending_transactions)}",
            f"  Fatals:      {len(self.fatal_mismatches)}",
            f"  Unsupported: {len(self.unsupported_features)}",
            f"  Truncated:   {len(self.truncated_files)}",
            f"  Warnings:    {len(self.warnings)}",
        ]
        for f in self.fatal_mismatches:
            lines.append(f"  [FATAL] {f}")
        for w in self.warnings:
            lines.append(f"  [WARN]  {w}")
        return "\n".join(lines)
