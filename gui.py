import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from collections import deque
import queue
import os
import threading
import time
from dataclasses import replace
from typing import Dict, Optional
from browser_manager import BrowserManager
from network_recorder import NetworkRecorder, finalize_capture_session
from storage import StorageManager
from config import AppConfig, config
from har_exporter import export_capture_to_har
import logging
from models import CaptureState, GUIEvent

logger = logging.getLogger(__name__)

_SCREENSHOT_MODES = ("off", "navigation", "interaction", "interval")
_SCREENSHOT_FORMATS = ("jpeg", "png")
_DIALOG_POLICIES = ("auto", "observe_cdp", "auto_safe", "accept", "dismiss")
_V2_TOGGLE_SPECS = (
    ("enable_console_capture", "Console & errors"),
    ("enable_dialog_capture", "Dialogs"),
    ("enable_web_storage_capture", "Web storage"),
    ("enable_indexeddb_capture", "IndexedDB"),
    ("enable_cache_storage_capture", "Cache Storage"),
    ("enable_live_cookies", "Live cookies"),
    ("enable_sse_capture", "SSE streams"),
    ("enable_worker_capture", "Workers"),
    ("enable_messaging_capture", "Messaging"),
    ("enable_webrtc_capture", "WebRTC"),
    ("enable_timing_capture", "Timing & TLS"),
    ("enable_env_metadata", "Environment metadata"),
)

_TERMINAL_CONTROL_STATES = (
    "ERROR",
    "CLOSED",
    "RECORDING_STOPPED",
    "NEW_SESSION_READY",
    "READY_TO_DESTROY",
    "HAR_EXPORT_DONE",
    "HAR_EXPORT_ERROR",
)


def _format_stream_counters(counters: Dict[str, int]) -> str:
    return (
        f"Console: {counters.get('console', 0)}  "
        f"Dialogs: {counters.get('dialogs', 0)}  "
        f"WebStor: {counters.get('web_storage', 0)}  "
        f"IDB: {counters.get('indexeddb', 0)}  "
        f"Cache: {counters.get('cache_storage', 0)}  "
        f"Cookies: {counters.get('cookies', 0)}  |  "
        f"SSE: {counters.get('sse', 0)}  "
        f"Workers: {counters.get('workers', 0)}  "
        f"Msg: {counters.get('messaging', 0)}  "
        f"WebRTC: {counters.get('webrtc', 0)}  "
        f"Shots: {counters.get('screenshots', 0)}  "
        f"Timing: {counters.get('timing', 0)}"
    )


_CONTROL_LOCKS: dict = {}
_CONTROL_LOCKS_GUARD = threading.Lock()


def _get_control_lock(control_q: queue.Queue) -> threading.Lock:
    qid = id(control_q)
    with _CONTROL_LOCKS_GUARD:
        lock = _CONTROL_LOCKS.get(qid)
        if lock is None:
            lock = threading.Lock()
            _CONTROL_LOCKS[qid] = lock
        return lock


def _put_control(
    control_q: Optional[queue.Queue],
    msg: dict,
    *,
    fallback_deque: Optional[deque] = None,
    fallback_lock: Optional[threading.Lock] = None,
    control_lock: Optional[threading.Lock] = None,
) -> bool:
    """Non-blocking emit onto bounded control_queue; preserves terminal states."""
    if control_q is None:
        return False
    try:
        control_q.put_nowait(msg)
        return True
    except queue.Full:
        lock = control_lock if control_lock is not None else _get_control_lock(control_q)
        overflow_terminals = []
        sent = False
        with lock:
            existing = []
            while True:
                try:
                    existing.append(control_q.get_nowait())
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
            for item in existing:
                try:
                    control_q.put_nowait(item)
                except queue.Full:
                    if (
                        isinstance(item, dict)
                        and item.get("state") in _TERMINAL_CONTROL_STATES
                    ):
                        overflow_terminals.append(item)
            try:
                control_q.put_nowait(msg)
                sent = True
            except queue.Full:
                if (
                    isinstance(msg, dict)
                    and msg.get("state") in _TERMINAL_CONTROL_STATES
                ):
                    overflow_terminals.append(msg)
        if overflow_terminals:
            if fallback_deque is not None and fallback_lock is not None:
                with fallback_lock:
                    fallback_deque.extend(overflow_terminals)
                logger.warning(
                    "control_queue full; latched %d terminal state(s) (latest=%s)",
                    len(overflow_terminals),
                    overflow_terminals[-1].get("state"),
                )
            else:
                logger.warning(
                    "control_queue full; could not enqueue state %s",
                    overflow_terminals[-1].get("state")
                    if isinstance(overflow_terminals[-1], dict)
                    else type(overflow_terminals[-1]).__name__,
                )
        return sent


class AppGUI:
    def __init__(self, root, cfg: Optional[AppConfig] = None):
        self.root = root
        self.root.title("Browser Network Recorder")
        self.root.geometry("1100x700")
        
        # Apply theme and styles
        self.style = ttk.Style()
        if "clam" in self.style.theme_names():
            self.style.theme_use("clam")
            
        # GUI requires a visible browser; never mutate the global config singleton.
        self.cfg = replace(cfg, headless=False) if cfg is not None else replace(config, headless=False)
            
        self.bg_color = "#f5f5f5"
        self.root.configure(background=self.bg_color)
        
        self.style.configure("TFrame", background=self.bg_color)
        self.style.configure("TLabel", background=self.bg_color, font=("Segoe UI", 10))
        self.style.configure("TLabelframe", background=self.bg_color)
        self.style.configure("TLabelframe.Label", font=("Segoe UI", 10, "bold"), background=self.bg_color)
        self.style.configure("TButton", font=("Segoe UI", 10))
        self.style.configure("Treeview.Heading", font=("Segoe UI", 10, "bold"))
        self.style.configure("Treeview", font=("Segoe UI", 9), rowheight=25)
        
        self.gui_queue = queue.Queue(maxsize=4096)
        self.gui_msg_queue = queue.Queue(maxsize=256)
        self._control_lock = threading.Lock()
        self._terminal_control_lock = threading.Lock()
        self._pending_terminal_msgs = deque()
        self.storage = None
        self.recorder = None
        self.browser_manager = None
        self._last_error = None
        self._session_gen: int = 0
        self._stopping: bool = False
        self._stop_thread: Optional[threading.Thread] = None
        self._resetting_session: bool = False
        self._closing: bool = False
        self._destroyed: bool = False
        self._poll_after_id: Optional[str] = None
        self._close_deadline: Optional[float] = None
        self._last_capture_dir: Optional[str] = None
        self._har_exporting: bool = False
        self._options_window: Optional[tk.Toplevel] = None
        self._last_stream_snapshot: Optional[tuple] = None
        self._max_tree_rows: int = 2000
        self._mode_label_to_key = {
            "Main Chrome (Pure CDP — No Runtime.enable)": "main_chrome_cdp",
            "Main Chrome (Your Logins & Cookies)": "main_chrome",
            "Isolated Chromium (Fresh Profile)": "isolated",
        }
        
        self.setup_ui()
        self.poll_queues()
        
    def setup_ui(self):
        # Top Controls Frame
        top_frame = ttk.Frame(self.root)
        top_frame.pack(fill=tk.X, padx=15, pady=10)
        
        self.btn_launch = ttk.Button(top_frame, text="Launch Browser", command=self.launch_browser, width=15)
        self.btn_launch.pack(side=tk.LEFT, padx=(0, 5))
        self.btn_start = ttk.Button(top_frame, text="Start Recording", command=self.start_recording, state=tk.DISABLED, width=15)
        self.btn_start.pack(side=tk.LEFT, padx=5)
        self.btn_stop = ttk.Button(top_frame, text="Stop Recording", command=self.stop_recording, state=tk.DISABLED, width=15)
        self.btn_stop.pack(side=tk.LEFT, padx=5)
        self.btn_new_session = ttk.Button(top_frame, text="New Session", command=self.new_session, width=15)
        self.btn_new_session.pack(side=tk.LEFT, padx=5)
        self.btn_export_har = ttk.Button(top_frame, text="Export HAR…", command=self.export_har, width=14)
        self.btn_export_har.pack(side=tk.LEFT, padx=5)
        
        # Status indicator
        self.lbl_browser_status = tk.Label(top_frame, text="Browser: Stopped", fg="#666666", bg=self.bg_color, font=("Segoe UI", 10, "bold"))
        self.lbl_browser_status.pack(side=tk.RIGHT, padx=10)
        
        # Directory and browser mode configuration
        dir_frame = ttk.Frame(self.root)
        dir_frame.pack(fill=tk.X, padx=15, pady=5)
        ttk.Label(dir_frame, text="Output Directory:").pack(side=tk.LEFT)
        self.dir_var = tk.StringVar(value=os.path.abspath(self.cfg.output_dir))
        ttk.Entry(dir_frame, textvariable=self.dir_var, width=48).pack(side=tk.LEFT, padx=(8, 5))
        ttk.Button(dir_frame, text="Browse", command=self.browse_dir).pack(side=tk.LEFT, padx=(0, 15))

        ttk.Label(dir_frame, text="Browser:").pack(side=tk.LEFT)
        self.mode_var = tk.StringVar(value="Main Chrome (Your Logins & Cookies)")
        self.cmb_mode = ttk.Combobox(
            dir_frame,
            textvariable=self.mode_var,
            values=list(self._mode_label_to_key.keys()),
            state="readonly",
            width=41,
        )
        self.cmb_mode.pack(side=tk.LEFT, padx=8)

        # Compact v2.0 capture settings row
        v2_frame = ttk.Frame(self.root)
        v2_frame.pack(fill=tk.X, padx=15, pady=(0, 5))

        ttk.Label(v2_frame, text="Screenshots:").pack(side=tk.LEFT)
        self.screenshot_mode_var = tk.StringVar(
            value=self.cfg.screenshot_mode if self.cfg.screenshot_mode in _SCREENSHOT_MODES else "off"
        )
        self.cmb_screenshot_mode = ttk.Combobox(
            v2_frame,
            textvariable=self.screenshot_mode_var,
            values=list(_SCREENSHOT_MODES),
            state="readonly",
            width=12,
        )
        self.cmb_screenshot_mode.pack(side=tk.LEFT, padx=(6, 14))

        ttk.Label(v2_frame, text="Format:").pack(side=tk.LEFT)
        self.screenshot_format_var = tk.StringVar(
            value=self.cfg.screenshot_format if self.cfg.screenshot_format in _SCREENSHOT_FORMATS else "jpeg"
        )
        self.cmb_screenshot_format = ttk.Combobox(
            v2_frame,
            textvariable=self.screenshot_format_var,
            values=list(_SCREENSHOT_FORMATS),
            state="readonly",
            width=6,
        )
        self.cmb_screenshot_format.pack(side=tk.LEFT, padx=(6, 14))

        ttk.Label(v2_frame, text="Dialogs:").pack(side=tk.LEFT)
        self.dialog_policy_var = tk.StringVar(
            value=self.cfg.dialog_policy if self.cfg.dialog_policy in _DIALOG_POLICIES else "auto"
        )
        self.cmb_dialog_policy = ttk.Combobox(
            v2_frame,
            textvariable=self.dialog_policy_var,
            values=list(_DIALOG_POLICIES),
            state="readonly",
            width=12,
        )
        self.cmb_dialog_policy.pack(side=tk.LEFT, padx=(6, 14))

        self._toggle_vars: Dict[str, tk.BooleanVar] = {
            field_name: tk.BooleanVar(value=bool(getattr(self.cfg, field_name, True)))
            for field_name, _label in _V2_TOGGLE_SPECS
        }
        self.max_screenshots_var = tk.StringVar(value=str(int(getattr(self.cfg, "max_screenshots", 100))))
        self.max_indexeddb_mb_var = tk.StringVar(
            value=str(max(1, int(getattr(self.cfg, "max_indexeddb_size", 25 * 1024 * 1024)) // (1024 * 1024)))
        )

        self.btn_options = ttk.Button(v2_frame, text="Options…", command=self.open_options_dialog, width=11)
        self.btn_options.pack(side=tk.LEFT)

        # Collapsible Chrome remote-debugging onboarding banner (packed only while waiting)
        self.debug_banner = tk.Frame(self.root, bg="#fff8e1", highlightbackground="#ffb300", highlightthickness=1, padx=10, pady=8)
        self.lbl_debug_info = tk.Label(
            self.debug_banner,
            text=(
                "Enable remote debugging in Chrome to attach with your logins & cookies:\n"
                "1. Open chrome://inspect/#remote-debugging in Chrome   "
                "2. Check 'Allow remote debugging for this browser instance'   "
                "3. Click 'Allow' when prompted"
            ),
            justify=tk.LEFT,
            bg="#fff8e1",
            fg="#5d4037",
            font=("Segoe UI", 9),
        )
        self.lbl_debug_info.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.btn_copy_debug_url = ttk.Button(self.debug_banner, text="Copy URL", command=self._copy_debug_url, width=12)
        self.btn_copy_debug_url.pack(side=tk.RIGHT, padx=(8, 0))
        ttk.Button(self.debug_banner, text="Cancel", command=self._cancel_launch, width=10).pack(side=tk.RIGHT, padx=(8, 0))
        
        # Statistics Panel
        self.stats_frame = ttk.LabelFrame(self.root, text="Statistics", padding=10)
        self.stats_frame.pack(fill=tk.X, padx=15, pady=10)
        
        self.lbl_stats = tk.Label(self.stats_frame, text="Ready. Click 'Launch Browser' to begin.", justify=tk.LEFT, font=("Consolas", 10), bg=self.bg_color)
        self.lbl_stats.pack(anchor=tk.W)
        self.lbl_stream_stats = tk.Label(
            self.stats_frame,
            text="",
            justify=tk.LEFT,
            font=("Consolas", 9),
            fg="#444444",
            bg=self.bg_color,
        )
        self.lbl_stream_stats.pack(anchor=tk.W, pady=(4, 0))
        
        # Data View (Treeview)
        tree_frame = ttk.Frame(self.root)
        tree_frame.pack(fill=tk.BOTH, expand=True, padx=15, pady=(5, 15))
        
        cols = ("Seq", "Time", "Type", "Method", "Status", "Size", "URL")
        self.tree = ttk.Treeview(tree_frame, columns=cols, show="headings", selectmode="browse")
        
        # Tag configuration for alternating rows
        self.tree.tag_configure('evenrow', background="#fdfdfd")
        self.tree.tag_configure('oddrow', background="#f4f4f9")
        self.tree.tag_configure('error', foreground="#d32f2f")
        
        self.tree.heading("Seq", text="Seq")
        self.tree.column("Seq", width=70, anchor=tk.CENTER)
        self.tree.heading("Time", text="Time")
        self.tree.column("Time", width=100, anchor=tk.CENTER)
        self.tree.heading("Type", text="Type")
        self.tree.column("Type", width=90, anchor=tk.CENTER)
        self.tree.heading("Method", text="Method")
        self.tree.column("Method", width=70, anchor=tk.CENTER)
        self.tree.heading("Status", text="Status")
        self.tree.column("Status", width=70, anchor=tk.CENTER)
        self.tree.heading("Size", text="Size")
        self.tree.column("Size", width=90, anchor=tk.E)
        self.tree.heading("URL", text="URL")
        self.tree.column("URL", width=500, anchor=tk.W)
        
        self.tree.pack(fill=tk.BOTH, expand=True, side=tk.LEFT)
        
        scrollbar = ttk.Scrollbar(tree_frame, orient=tk.VERTICAL, command=self.tree.yview)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.configure(yscrollcommand=scrollbar.set)
        
        self.tree_item_map = {}  # Maps transaction sequence to tree item ID
        self._tree_order = deque()  # FIFO sequence order for O(1) eviction
        
    def browse_dir(self):
        d = filedialog.askdirectory()
        if d: self.dir_var.set(d)

    def _copy_debug_url(self):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append("chrome://inspect/#remote-debugging")
            self.root.update()
            self.btn_copy_debug_url.config(text="Copied!")
            self.root.after(2000, lambda: self.btn_copy_debug_url.config(text="Copy URL"))
        except Exception:
            pass

    def _cancel_launch(self):
        self._hide_debug_banner()
        if self.browser_manager and self.browser_manager.is_alive():
            self.browser_manager.stop()

    def _show_debug_banner(self):
        if not self.debug_banner.winfo_ismapped():
            self.debug_banner.pack(fill=tk.X, padx=15, pady=(0, 8), before=self.stats_frame)

    def _hide_debug_banner(self):
        if self.debug_banner.winfo_ismapped():
            self.debug_banner.pack_forget()
        
    def _clear_tree(self):
        self._tree_order.clear()
        self.tree_item_map.clear()
        for item in self.tree.get_children():
            self.tree.delete(item)

    def _emit_control(self, control_q: Optional[queue.Queue], msg: dict) -> bool:
        return _put_control(
            control_q,
            msg,
            fallback_deque=self._pending_terminal_msgs,
            fallback_lock=self._terminal_control_lock,
            control_lock=self._control_lock,
        )

    def _drain_pending_control_msgs(self) -> list:
        pending = []
        with self._terminal_control_lock:
            if self._pending_terminal_msgs:
                pending.extend(self._pending_terminal_msgs)
                self._pending_terminal_msgs.clear()
        bm = self.browser_manager
        if bm is not None and callable(getattr(bm, "drain_pending_terminal_states", None)):
            pending.extend(bm.drain_pending_terminal_states())
        return pending

    def _set_settings_enabled(self, enabled: bool):
        cmb_state = "readonly" if enabled else tk.DISABLED
        btn_state = tk.NORMAL if enabled else tk.DISABLED
        for widget in (
            self.cmb_screenshot_mode,
            self.cmb_screenshot_format,
            self.cmb_dialog_policy,
        ):
            widget.config(state=cmb_state)
        self.btn_options.config(state=btn_state)
        if not enabled and self._options_window is not None:
            try:
                if self._options_window.winfo_exists():
                    self._options_window.destroy()
            except tk.TclError:
                pass
            self._options_window = None

    def _sync_cfg_from_controls(self) -> AppConfig:
        ss_mode = self.screenshot_mode_var.get().strip().lower()
        if ss_mode not in _SCREENSHOT_MODES:
            ss_mode = self.cfg.screenshot_mode
        ss_fmt = self.screenshot_format_var.get().strip().lower()
        if ss_fmt not in _SCREENSHOT_FORMATS:
            ss_fmt = self.cfg.screenshot_format
        dlg_policy = self.dialog_policy_var.get().strip().lower()
        if dlg_policy not in _DIALOG_POLICIES:
            dlg_policy = self.cfg.dialog_policy

        try:
            max_ss = int(self.max_screenshots_var.get().strip())
            if max_ss < 0:
                raise ValueError("negative")
        except (TypeError, ValueError):
            max_ss = self.cfg.max_screenshots

        try:
            max_idb_mb = int(self.max_indexeddb_mb_var.get().strip())
            if max_idb_mb <= 0:
                raise ValueError("non-positive")
            max_idb_bytes = max_idb_mb * 1024 * 1024
        except (TypeError, ValueError):
            max_idb_bytes = self.cfg.max_indexeddb_size

        updates = {
            "screenshot_mode": ss_mode,
            "screenshot_format": ss_fmt,
            "dialog_policy": dlg_policy,
            "max_screenshots": max_ss,
            "max_indexeddb_size": max_idb_bytes,
            "headless": False,
        }
        for field_name, _label in _V2_TOGGLE_SPECS:
            updates[field_name] = bool(self._toggle_vars[field_name].get())
        self.cfg = replace(self.cfg, **updates)
        return self.cfg

    def open_options_dialog(self):
        if self._closing or self._stopping or self._resetting_session:
            return
        if self._options_window is not None:
            try:
                if self._options_window.winfo_exists():
                    self._options_window.lift()
                    self._options_window.focus_force()
                    return
            except tk.TclError:
                pass
            self._options_window = None

        win = tk.Toplevel(self.root)
        win.title("Capture Options")
        win.configure(background=self.bg_color)
        win.resizable(False, False)
        win.transient(self.root)
        win.grab_set()
        self._options_window = win

        body = ttk.Frame(win, padding=14)
        body.pack(fill=tk.BOTH, expand=True)

        toggles_frame = ttk.LabelFrame(body, text="Capture Streams", padding=10)
        toggles_frame.pack(fill=tk.X)

        draft_toggles = {
            field_name: tk.BooleanVar(value=bool(self._toggle_vars[field_name].get()))
            for field_name, _label in _V2_TOGGLE_SPECS
        }
        for idx, (field_name, label) in enumerate(_V2_TOGGLE_SPECS):
            row, col = divmod(idx, 2)
            ttk.Checkbutton(
                toggles_frame,
                text=label,
                variable=draft_toggles[field_name],
            ).grid(row=row, column=col, sticky=tk.W, padx=(0, 20), pady=3)

        limits_frame = ttk.LabelFrame(body, text="Limits", padding=10)
        limits_frame.pack(fill=tk.X, pady=(10, 0))

        draft_max_ss = tk.StringVar(value=self.max_screenshots_var.get())
        draft_max_idb_mb = tk.StringVar(value=self.max_indexeddb_mb_var.get())

        ttk.Label(limits_frame, text="Max screenshots:").grid(row=0, column=0, sticky=tk.W, pady=3)
        ttk.Entry(limits_frame, textvariable=draft_max_ss, width=10).grid(row=0, column=1, sticky=tk.W, padx=(8, 20), pady=3)

        ttk.Label(limits_frame, text="Max IndexedDB (MB):").grid(row=0, column=2, sticky=tk.W, pady=3)
        ttk.Entry(limits_frame, textvariable=draft_max_idb_mb, width=10).grid(row=0, column=3, sticky=tk.W, padx=(8, 0), pady=3)

        btn_frame = ttk.Frame(body)
        btn_frame.pack(fill=tk.X, pady=(12, 0))

        def _close_modal():
            self._options_window = None
            try:
                win.destroy()
            except tk.TclError:
                pass

        def _apply_modal():
            try:
                max_ss = int(draft_max_ss.get().strip())
                if max_ss < 0:
                    raise ValueError("Max screenshots must be 0 or greater.")
            except ValueError:
                messagebox.showerror("Invalid Value", "Max screenshots must be a non-negative integer.", parent=win)
                return
            try:
                max_idb_mb = int(draft_max_idb_mb.get().strip())
                if max_idb_mb <= 0:
                    raise ValueError("Max IndexedDB size must be greater than 0 MB.")
            except ValueError:
                messagebox.showerror("Invalid Value", "Max IndexedDB (MB) must be a positive integer.", parent=win)
                return

            for field_name, _label in _V2_TOGGLE_SPECS:
                self._toggle_vars[field_name].set(bool(draft_toggles[field_name].get()))
            self.max_screenshots_var.set(str(max_ss))
            self.max_indexeddb_mb_var.set(str(max_idb_mb))
            self._sync_cfg_from_controls()
            _close_modal()

        win.protocol("WM_DELETE_WINDOW", _close_modal)
        ttk.Button(btn_frame, text="Cancel", command=_close_modal, width=10).pack(side=tk.RIGHT, padx=(6, 0))
        ttk.Button(btn_frame, text="Apply", command=_apply_modal, width=10).pack(side=tk.RIGHT)

    def export_har(self):
        if self._har_exporting or self._closing:
            return
        src_dir = self._last_capture_dir if (self._last_capture_dir and os.path.isdir(self._last_capture_dir)) else ""
        if not src_dir:
            src_dir = filedialog.askdirectory(title="Select capture directory to export")
            if not src_dir:
                return
        default_name = os.path.basename(os.path.normpath(src_dir)) + ".har"
        out_path = filedialog.asksaveasfilename(
            title="Export HAR",
            defaultextension=".har",
            initialfile=default_name,
            filetypes=[("HAR files", "*.har"), ("JSON files", "*.json"), ("All files", "*.*")],
        )
        if not out_path:
            return
        self._start_har_export(src_dir, out_path)

    def _start_har_export(self, src_dir: str, out_path: str) -> threading.Thread:
        self._har_exporting = True
        self.btn_export_har.config(state=tk.DISABLED)
        control_q = self.gui_msg_queue

        def _har_export_worker():
            try:
                summary = export_capture_to_har(src_dir, out_path)
            except Exception as exc:
                logger.exception("HAR export failed: %s", exc)
                self._emit_control(
                    control_q,
                    {
                        "type": "STATE",
                        "state": "HAR_EXPORT_ERROR",
                        "error": str(exc),
                        "src_dir": src_dir,
                        "output_path": out_path,
                    },
                )
                return
            self._emit_control(
                control_q,
                {
                    "type": "STATE",
                    "state": "HAR_EXPORT_DONE",
                    "summary": summary,
                    "src_dir": src_dir,
                    "output_path": out_path,
                },
            )

        t = threading.Thread(target=_har_export_worker, daemon=True)
        t.start()
        return t

    def launch_browser(self):
        if self._stopping or self._resetting_session or self._closing:
            return
        if self.browser_manager and self.browser_manager.is_alive():
            messagebox.showinfo("Info", "Browser is already running.")
            return

        self._sync_cfg_from_controls()
        self._last_error = None
        self._last_stream_snapshot = None
        self._session_gen += 1
        self._hide_debug_banner()
        with self._terminal_control_lock:
            self._pending_terminal_msgs.clear()
        for q in (self.gui_msg_queue, self.gui_queue):
            while True:
                try:
                    q.get_nowait()
                except queue.Empty:
                    break
        self.btn_launch.config(state=tk.DISABLED)
        self.cmb_mode.config(state=tk.DISABLED)
        self._set_settings_enabled(False)
        self.lbl_browser_status.config(text="Browser: Starting...", fg="#ff9800")
        
        base_dir = self.dir_var.get()
        selected_mode = self._mode_label_to_key.get(self.mode_var.get(), "main_chrome")
        try:
            self.storage = StorageManager(base_dir, cfg=self.cfg)
        except OSError as exc:
            self._last_error = f"Failed to initialize storage: {exc}"
            self.lbl_browser_status.config(text="Browser: Storage ERROR", fg="#f44336")
            self.lbl_stats.config(text=f"Error: {self._last_error}")
            self.btn_launch.config(state=tk.NORMAL)
            self.cmb_mode.config(state="readonly")
            self._set_settings_enabled(True)
            return
        self.recorder = NetworkRecorder(self.storage, self.gui_queue, cfg=self.cfg)
        self.browser_manager = BrowserManager(
            self.recorder, self.gui_msg_queue, browser_mode=selected_mode, cfg=self.cfg
        )
        self.browser_manager.start()
        
    def start_recording(self):
        if self._stopping or self._resetting_session or self._closing:
            return
        if self.recorder:
            self._sync_cfg_from_controls()
            if self.recorder.state == CaptureState.SEALED:
                prev_worker = getattr(self.recorder, "persistence_worker", None)
                if prev_worker is not None and prev_worker.is_alive():
                    self.lbl_stats.config(text="Previous session is still flushing; please retry in a moment.")
                    return
                try:
                    new_storage = StorageManager(self.dir_var.get(), cfg=self.cfg)
                except OSError as exc:
                    self._last_error = f"Failed to initialize storage: {exc}"
                    self.lbl_browser_status.config(text="Browser: Storage ERROR", fg="#f44336")
                    self.lbl_stats.config(text=f"Error: {self._last_error}")
                    return
                self._session_gen += 1
                self.storage = new_storage
                self.recorder.cfg = self.cfg
                self.recorder.prepare_next_session(new_storage)
                if self.browser_manager is not None:
                    self.browser_manager.cfg = self.cfg
                    if hasattr(self.browser_manager, "apply_capabilities"):
                        self.browser_manager.apply_capabilities(new_storage)
                self._clear_tree()
            else:
                self.recorder.cfg = self.cfg
                if self.storage is not None:
                    self.storage.cfg = self.cfg
                if self.browser_manager is not None:
                    self.browser_manager.cfg = self.cfg
                    if self.storage is not None and hasattr(self.browser_manager, "apply_capabilities"):
                        self.browser_manager.apply_capabilities(self.storage)
            self._last_error = None
            self._last_stream_snapshot = None
            self.recorder.start_recording()
            self.btn_start.config(state=tk.DISABLED)
            self.btn_stop.config(state=tk.NORMAL)
            self._set_settings_enabled(False)

    def _begin_async_stop(self, from_browser_exit: bool = False):
        if self._stopping or self._resetting_session:
            return
        if (
            self.recorder is None
            or self.recorder.state not in (CaptureState.RECORDING, CaptureState.DRAINING)
        ):
            is_alive = bool(self.browser_manager and self.browser_manager.is_alive())
            self.btn_start.config(
                state=tk.NORMAL if (is_alive and not from_browser_exit and not self._closing) else tk.DISABLED
            )
            self.btn_stop.config(state=tk.DISABLED)
            return

        self._stopping = True
        self.btn_start.config(state=tk.DISABLED)
        self.btn_stop.config(state=tk.DISABLED)
        self.btn_new_session.config(state=tk.DISABLED)
        self.btn_launch.config(state=tk.DISABLED)
        self.cmb_mode.config(state=tk.DISABLED)
        self._set_settings_enabled(False)
        self.lbl_browser_status.config(text="Browser: Stopping & Flushing...", fg="#ff9800")

        recorder = self.recorder
        browser_manager = self.browser_manager
        storage = self.storage
        control_q = self.gui_msg_queue
        session_gen = self._session_gen

        def _stop_worker():
            res = None
            error_text = None
            try:
                res = finalize_capture_session(
                    recorder,
                    browser_manager,
                    storage,
                    stop_browser=False,
                )
            except Exception as exc:
                error_text = str(exc)
                logger.exception("Async stop_recording failed: %s", exc)
            self._emit_control(
                control_q,
                {
                    "type": "STATE",
                    "state": "RECORDING_STOPPED",
                    "finalize_result": res,
                    "from_browser_exit": from_browser_exit,
                    "error": error_text,
                    "session_gen": session_gen,
                    "storage": storage,
                },
            )

        stop_thread = threading.Thread(target=_stop_worker, daemon=True)
        self._stop_thread = stop_thread
        stop_thread.start()

    def _handle_recording_stopped(self, msg: dict):
        self._stopping = False
        self._stop_thread = None
        if self._closing or self._resetting_session:
            return

        res = msg.get("finalize_result")
        from_browser_exit = bool(msg.get("from_browser_exit", False))
        worker_error = msg.get("error")
        is_alive = bool(self.browser_manager and self.browser_manager.is_alive()) and not from_browser_exit
        final_dir = ""
        if res is not None and getattr(res, "capture_dir", ""):
            final_dir = str(res.capture_dir)
        elif msg.get("storage") is not None:
            final_dir = str(getattr(msg.get("storage"), "capture_dir", "") or "")
        elif self.storage is not None:
            final_dir = str(getattr(self.storage, "capture_dir", "") or "")
        if final_dir:
            self._last_capture_dir = final_dir

        if res is not None and not res.ok:
            err_msg = "; ".join(res.storage_errors) or "Storage finalization failed"
            if self._last_error:
                self._last_error = f"{self._last_error} | Storage error: {err_msg}"
                self.lbl_stats.config(text=f"Error: {self._last_error}")
            else:
                self._last_error = err_msg
                self.lbl_browser_status.config(text="Browser: Storage ERROR", fg="#f44336")
                self.lbl_stats.config(text=f"Storage error: {self._last_error}")
        elif worker_error:
            if self._last_error:
                self._last_error = f"{self._last_error} | Storage error: {worker_error}"
                self.lbl_stats.config(text=f"Error: {self._last_error}")
            else:
                self._last_error = worker_error
                self.lbl_browser_status.config(text="Browser: Storage ERROR", fg="#f44336")
                self.lbl_stats.config(text=f"Storage error: {self._last_error}")
        elif not self._last_error:
            self.lbl_browser_status.config(
                text="Browser: Running" if is_alive else "Browser: Stopped",
                fg="#4caf50" if is_alive else "#666666",
            )
            stats_summary = self._format_saved_summary(res)
            self.lbl_stats.config(text=stats_summary)

        self.btn_start.config(state=tk.NORMAL if is_alive else tk.DISABLED)
        self.btn_stop.config(state=tk.DISABLED)
        self.btn_new_session.config(state=tk.NORMAL)
        self._set_settings_enabled(True)
        if not is_alive:
            self.btn_launch.config(state=tk.NORMAL)
            self.cmb_mode.config(state="readonly")
        self._update_stream_stats(force=True)

    def _get_dropped_ui_events(self) -> int:
        if self.recorder is None:
            return 0
        val = getattr(self.recorder, "dropped_ui_events", 0)
        if isinstance(val, int) and not isinstance(val, bool):
            return val
        return 0

    def _format_saved_summary(self, finalize_res=None) -> str:
        lines = []
        dropped_ui = self._get_dropped_ui_events()
        dropped_bodies = 0
        if self.storage is not None:
            with self.storage.lock:
                s = dict(self.storage.stats)
                metrics = dict(getattr(self.storage, "runtime_metrics", {}))
            mb_saved = s["bytes_saved"] / (1024 * 1024)
            lines.append(
                f"Requests: {s['requests']:<8} Responses: {s['responses']:<8} Failed: {s['failed']:<8} Saved Data: {mb_saved:.2f} MB"
            )
            dropped_ui = max(dropped_ui, int(metrics.get("dropped_ui_events", 0) or 0))
            dropped_bodies = int(metrics.get("dropped_bodies", 0) or 0)
        capture_dir = ""
        if finalize_res is not None and getattr(finalize_res, "capture_dir", ""):
            capture_dir = finalize_res.capture_dir
        elif self.storage is not None:
            capture_dir = getattr(self.storage, "capture_dir", "")
        if capture_dir:
            lines.append(f"Saved capture to: {capture_dir}")
        else:
            lines.append("Recording stopped.")
        drops = []
        if dropped_ui > 0:
            drops.append(f"UI Dropped: {dropped_ui}")
        if dropped_bodies > 0:
            drops.append(f"Bodies Dropped: {dropped_bodies}")
        if drops:
            lines.append(" | ".join(drops))
        return "\n".join(lines)

    def stop_recording(self):
        self._begin_async_stop(from_browser_exit=False)
            
    def new_session(self):
        if self._resetting_session or self._closing:
            return
        self._resetting_session = True
        self.btn_launch.config(state=tk.DISABLED)
        self.btn_start.config(state=tk.DISABLED)
        self.btn_stop.config(state=tk.DISABLED)
        self.btn_new_session.config(state=tk.DISABLED)
        self.cmb_mode.config(state=tk.DISABLED)
        self._set_settings_enabled(False)
        self.lbl_browser_status.config(text="Browser: Closing & Draining...", fg="#ff9800")

        stop_thread = self._stop_thread
        recorder = self.recorder
        browser_manager = self.browser_manager
        storage = self.storage
        control_q = self.gui_msg_queue

        def _new_session_worker():
            if stop_thread is not None and stop_thread.is_alive():
                stop_thread.join(timeout=35.0)
            finalize_res = None
            error_text = None
            if recorder is not None:
                try:
                    finalize_res = finalize_capture_session(
                        recorder,
                        browser_manager,
                        storage,
                        stop_browser=True,
                        join_timeout=30.0,
                    )
                except Exception as exc:
                    error_text = str(exc)
                    logger.exception("New session finalization failed: %s", exc)
            elif browser_manager is not None and browser_manager.is_alive():
                browser_manager.stop()
                browser_manager.join(timeout=30.0)
            prev_worker = getattr(recorder, "persistence_worker", None)
            self._emit_control(
                control_q,
                {
                    "type": "STATE",
                    "state": "NEW_SESSION_READY",
                    "finalize_result": finalize_res,
                    "error": error_text,
                    "prev_bm": browser_manager,
                    "prev_worker": prev_worker,
                    "stop_thread": stop_thread,
                },
            )

        threading.Thread(target=_new_session_worker, daemon=True).start()

    def _reset_ui_for_new_session(
        self,
        finalize_res=None,
        prev_browser_manager=None,
        prev_worker=None,
        stop_thread=None,
        msg_error=None,
    ):
        self._resetting_session = False
        if self._closing:
            return
        self.btn_new_session.config(state=tk.NORMAL)
        if (finalize_res is not None and not finalize_res.ok) or msg_error:
            err_msg = (
                "; ".join(finalize_res.storage_errors)
                if (finalize_res is not None and finalize_res.storage_errors)
                else (msg_error or "Storage finalization failed")
            )
            self._last_error = err_msg
            self.lbl_browser_status.config(text="Browser: Storage ERROR", fg="#f44336")
            self.lbl_stats.config(text=f"Storage error: {self._last_error}")
            self.btn_launch.config(state=tk.NORMAL)
            self.cmb_mode.config(state="readonly")
            self._set_settings_enabled(True)
            return
        if (
            (prev_browser_manager is not None and prev_browser_manager.is_alive())
            or (prev_worker is not None and prev_worker.is_alive())
            or (stop_thread is not None and stop_thread.is_alive())
        ):
            self._last_error = "Previous browser did not exit in time; close it and retry."
            self.lbl_browser_status.config(text="Browser: Still Closing", fg="#f44336")
            self.lbl_stats.config(text=f"Error: {self._last_error}")
            self.btn_launch.config(state=tk.NORMAL)
            self.cmb_mode.config(state="readonly")
            self._set_settings_enabled(True)
            return
        self._stopping = False
        self._stop_thread = None
        self._clear_tree()
        self.btn_launch.config(state=tk.NORMAL)
        self.cmb_mode.config(state="readonly")
        self._set_settings_enabled(True)
        self.launch_browser()
        
    def poll_queues(self):
        if self._destroyed:
            return
        # Poll Browser & coordinator control messages (latched terminal messages first)
        control_msgs = self._drain_pending_control_msgs()
        try:
            while True:
                control_msgs.append(self.gui_msg_queue.get_nowait())
        except queue.Empty:
            pass

        for msg in control_msgs:
            if msg["type"] == "STATE":
                state = msg["state"]
                if state == "READY_TO_DESTROY":
                    self._finish_destroy()
                    return
                elif state == "HAR_EXPORT_DONE":
                    self._har_exporting = False
                    if not self._closing and not self._destroyed:
                        self.btn_export_har.config(state=tk.NORMAL)
                        summary = msg.get("summary") or {}
                        out_path = msg.get("output_path") or summary.get("output_path", "")
                        messagebox.showinfo(
                            "HAR Export Complete",
                            f"Exported {summary.get('entries', 0)} entries "
                            f"({summary.get('pages', 0)} pages, "
                            f"{summary.get('websocket_events', 0)} WS events) to:\n{out_path}",
                            parent=self.root,
                        )
                elif state == "HAR_EXPORT_ERROR":
                    self._har_exporting = False
                    if not self._closing and not self._destroyed:
                        self.btn_export_har.config(state=tk.NORMAL)
                        err = msg.get("error") or "Unknown HAR export error"
                        messagebox.showerror("HAR Export Failed", err, parent=self.root)
                elif state == "RECORDING_STOPPED":
                    msg_gen = msg.get("session_gen")
                    msg_storage = msg.get("storage")
                    if (msg_gen is not None and msg_gen != self._session_gen) or (
                        msg_storage is not None and msg_storage is not self.storage
                    ):
                        logger.debug(
                            "Ignoring stale RECORDING_STOPPED (msg_gen=%s, current=%s)",
                            msg_gen,
                            self._session_gen,
                        )
                        continue
                    self._stopping = False
                    self._stop_thread = None
                    if self._closing or self._resetting_session:
                        continue
                    self._handle_recording_stopped(msg)
                elif state == "NEW_SESSION_READY":
                    self._reset_ui_for_new_session(
                        finalize_res=msg.get("finalize_result"),
                        prev_browser_manager=msg.get("prev_bm"),
                        prev_worker=msg.get("prev_worker"),
                        stop_thread=msg.get("stop_thread"),
                        msg_error=msg.get("error"),
                    )
                elif state == "WAITING_FOR_CHROME_DEBUG":
                    if self._closing or self._resetting_session:
                        continue
                    self._show_debug_banner()
                    self.lbl_browser_status.config(text="Browser: Enable Remote Debugging in Chrome", fg="#e65100")
                    self.lbl_stats.config(
                        text=(
                            "Waiting for Chrome remote debugging...\n"
                            "Open chrome://inspect/#remote-debugging in Chrome and check 'Allow remote debugging for this browser instance'."
                        )
                    )
                elif state == "CONNECTING_CHROME":
                    if self._closing or self._resetting_session:
                        continue
                    self._show_debug_banner()
                    self.lbl_browser_status.config(text="Browser: Click 'Allow' in Chrome...", fg="#ff9800")
                    self.lbl_stats.config(text="Connecting to Chrome... If Chrome prompts 'Allow remote debugging?', click Allow.")
                elif state == "READY":
                    if self._closing or self._resetting_session:
                        continue
                    self._last_error = None
                    self._hide_debug_banner()
                    self.lbl_browser_status.config(text="Browser: Running", fg="#4caf50")
                    if not self._stopping:
                        self.btn_start.config(state=tk.NORMAL)
                        if not self.recorder or not self.recorder.recording:
                            self._set_settings_enabled(True)
                    if not self.recorder or not self.recorder.recording:
                        self.lbl_stats.config(text="Browser attached and ready. Click 'Start Recording' to capture traffic.")
                elif state == "ERROR":
                    self._hide_debug_banner()
                    if self._closing:
                        continue
                    self._last_error = msg.get("error") or "Browser error"
                    self.lbl_browser_status.config(text="Browser: ERROR", fg="#f44336")
                    self.lbl_stats.config(text=f"Error: {self._last_error}")
                    if self._resetting_session:
                        continue
                    if (
                        self.recorder is not None
                        and self.recorder.state in (CaptureState.RECORDING, CaptureState.DRAINING)
                        and not self._stopping
                    ):
                        self._begin_async_stop(from_browser_exit=True)
                    elif not self._stopping:
                        self.btn_launch.config(state=tk.NORMAL)
                        self.cmb_mode.config(state="readonly")
                        self._set_settings_enabled(True)
                        self.btn_start.config(state=tk.DISABLED)
                        self.btn_stop.config(state=tk.DISABLED)
                elif state == "CLOSED":
                    self._hide_debug_banner()
                    if self._closing or self._resetting_session:
                        continue
                    if not self._last_error:
                        self.lbl_browser_status.config(text="Browser: CLOSED", fg="#f44336")
                    if (
                        self.recorder is not None
                        and self.recorder.state in (CaptureState.RECORDING, CaptureState.DRAINING)
                        and not self._stopping
                    ):
                        self._begin_async_stop(from_browser_exit=True)
                    elif not self._stopping:
                        self.btn_launch.config(state=tk.NORMAL)
                        self.cmb_mode.config(state="readonly")
                        self._set_settings_enabled(True)
                        self.btn_start.config(state=tk.DISABLED)
                        self.btn_stop.config(state=tk.DISABLED)

        if self._closing and self._close_deadline is not None and time.monotonic() >= self._close_deadline:
            self._finish_destroy()
            return

        # Poll Network events
        updates = 0
        txn_updates = 0
        try:
            if not self._closing:
                while updates < 100:
                    event: GUIEvent = self.gui_queue.get_nowait()
                    if not isinstance(event, dict):
                        txn_updates += 1
                    self.handle_gui_event(event)
                    updates += 1
        except queue.Empty:
            pass
        finally:
            if self._destroyed:
                return
            if txn_updates > 0 and self.storage and not self._last_error and not self._closing and not self._stopping:
                self.update_stats()
            elif not self._closing and not self._stopping and self.browser_manager is not None:
                self._update_stream_stats()
            if not self._destroyed:
                try:
                    self._poll_after_id = self.root.after(50, self.poll_queues)
                except tk.TclError:
                    self._destroyed = True
            
    def handle_gui_event(self, event):
        # Handle dictionary events (e.g. {"type": "COMPLETED"} or {"type": "WS_UPDATED"})
        if isinstance(event, dict):
            return
            
        txn = event.transaction
        seq = f"{txn.sequence:06d}"
        time_str = txn.request_time.split('T')[-1][:12]
        
        if event.type == "STARTED":
            if txn.sequence not in self.tree_item_map:
                tags = ('evenrow',) if txn.sequence % 2 == 0 else ('oddrow',)
                item = self.tree.insert("", "end", values=(
                    seq, time_str, txn.resource_type, txn.method,
                    "(pending)", "", txn.url
                ), tags=tags)
                self.tree_item_map[txn.sequence] = item
                self._tree_order.append(txn.sequence)
                
                # O(1) auto-truncation to avoid memory bloat
                while len(self._tree_order) > self._max_tree_rows:
                    oldest_seq = self._tree_order.popleft()
                    oldest_item = self.tree_item_map.pop(oldest_seq, None)
                    if oldest_item and self.tree.exists(oldest_item):
                        self.tree.delete(oldest_item)

        elif event.type in ["UPDATED", "COMPLETED", "FAILED"]:
            item = self.tree_item_map.get(txn.sequence)
            if item and self.tree.exists(item):
                size_str = ""
                if txn.resource:
                    size_str = f"{txn.resource.size} B"
                elif getattr(event, "body_size", None) is not None:
                    size_str = f"{event.body_size} B"
                
                status_str = str(txn.status) if txn.status else ""
                
                tags = ('evenrow',) if txn.sequence % 2 == 0 else ('oddrow',)
                if event.type == "FAILED" or (txn.status and txn.status >= 400):
                    if event.type == "FAILED":
                        status_str = "FAILED"
                    tags = ('error',)
                    
                self.tree.item(item, values=(
                    seq, time_str, txn.resource_type, txn.method,
                    status_str, size_str, txn.url
                ), tags=tags)
            
    def _update_stream_stats(self, force: bool = False):
        bm = self.browser_manager
        if bm is None or not callable(getattr(bm, "get_stream_counters", None)):
            if force:
                self.lbl_stream_stats.config(text="")
            return
        counters = bm.get_stream_counters()
        if not isinstance(counters, dict):
            return
        snap = tuple(sorted(counters.items()))
        if not force and snap == self._last_stream_snapshot:
            return
        self._last_stream_snapshot = snap
        self.lbl_stream_stats.config(text=_format_stream_counters(counters))

    def update_stats(self):
        if self.storage:
            with self.storage.lock:
                s = dict(self.storage.stats)
            mb_saved = s['bytes_saved'] / (1024 * 1024)
            txt = (f"Requests: {s['requests']:<8} Responses: {s['responses']:<8} Failed: {s['failed']:<8} Saved Data: {mb_saved:.2f} MB\n"
                   f"HTML: {s['html']:<12} JS: {s['js']:<15} CSS: {s['css']:<14} JSON: {s['json']:<12}\n"
                   f"Images: {s['images']:<10} Fonts: {s['fonts']:<12} Media: {s['media']:<12} Other: {s['other']:<11}")
            dropped = self._get_dropped_ui_events()
            if dropped > 0:
                txt += f"\nUI Dropped: {dropped}"
            self.lbl_stats.config(text=txt)
        self._update_stream_stats(force=True)

    def _finish_destroy(self):
        if self._destroyed:
            return
        self._destroyed = True
        if self._poll_after_id is not None:
            try:
                self.root.after_cancel(self._poll_after_id)
            except (tk.TclError, ValueError):
                pass
            self._poll_after_id = None
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def on_closing(self):
        if self._closing:
            return
        self._closing = True
        self._close_deadline = time.monotonic() + 15.0
        self.btn_launch.config(state=tk.DISABLED)
        self.btn_start.config(state=tk.DISABLED)
        self.btn_stop.config(state=tk.DISABLED)
        self.btn_new_session.config(state=tk.DISABLED)
        self.btn_export_har.config(state=tk.DISABLED)
        self.cmb_mode.config(state=tk.DISABLED)
        self._set_settings_enabled(False)
        self.lbl_browser_status.config(text="Browser: Finalizing before exit...", fg="#ff9800")

        stop_thread = self._stop_thread
        recorder = self.recorder
        browser_manager = self.browser_manager
        storage = self.storage
        control_q = self.gui_msg_queue

        def _close_worker():
            if stop_thread is not None and stop_thread.is_alive():
                stop_thread.join(timeout=12.0)
            if recorder is not None:
                try:
                    res = finalize_capture_session(
                        recorder,
                        browser_manager,
                        storage,
                        stop_browser=True,
                        join_timeout=10.0,
                    )
                    if not res.ok:
                        logger.error(
                            "Storage finalization failed on close: %s",
                            "; ".join(res.storage_errors),
                        )
                except Exception as exc:
                    logger.exception("Error finalizing capture session on close: %s", exc)
            elif browser_manager is not None and browser_manager.is_alive():
                browser_manager.stop()
                browser_manager.join(timeout=10.0)
            self._emit_control(control_q, {"type": "STATE", "state": "READY_TO_DESTROY"})

        threading.Thread(target=_close_worker, daemon=True).start()
