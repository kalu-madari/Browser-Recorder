import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import queue
import os
import threading
from browser_manager import BrowserManager
from network_recorder import NetworkRecorder, finalize_capture_session
from storage import StorageManager
from config import config
import logging
from models import CaptureState, GUIEvent

logger = logging.getLogger(__name__)

class AppGUI:
    def __init__(self, root):
        self.root = root
        self.root.title("Browser Network Recorder")
        self.root.geometry("1100x700")
        
        # Apply theme and styles
        self.style = ttk.Style()
        if "clam" in self.style.theme_names():
            self.style.theme_use("clam")
            
        # GUI requires a visible browser
        config.headless = False
            
        self.bg_color = "#f5f5f5"
        self.root.configure(background=self.bg_color)
        
        self.style.configure("TFrame", background=self.bg_color)
        self.style.configure("TLabel", background=self.bg_color, font=("Segoe UI", 10))
        self.style.configure("TLabelframe", background=self.bg_color)
        self.style.configure("TLabelframe.Label", font=("Segoe UI", 10, "bold"), background=self.bg_color)
        self.style.configure("TButton", font=("Segoe UI", 10))
        self.style.configure("Treeview.Heading", font=("Segoe UI", 10, "bold"))
        self.style.configure("Treeview", font=("Segoe UI", 9), rowheight=25)
        
        self.gui_queue = queue.Queue()
        self.gui_msg_queue = queue.Queue()
        self.storage = None
        self.recorder = None
        self.browser_manager = None
        self._last_error = None
        self._resetting_session = False
        self._mode_label_to_key = {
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
        
        # Status indicator
        self.lbl_browser_status = tk.Label(top_frame, text="Browser: Stopped", fg="#666666", bg=self.bg_color, font=("Segoe UI", 10, "bold"))
        self.lbl_browser_status.pack(side=tk.RIGHT, padx=10)
        
        # Directory and browser mode configuration
        dir_frame = ttk.Frame(self.root)
        dir_frame.pack(fill=tk.X, padx=15, pady=5)
        ttk.Label(dir_frame, text="Output Directory:").pack(side=tk.LEFT)
        self.dir_var = tk.StringVar(value=os.path.abspath(config.output_dir))
        ttk.Entry(dir_frame, textvariable=self.dir_var, width=48).pack(side=tk.LEFT, padx=(8, 5))
        ttk.Button(dir_frame, text="Browse", command=self.browse_dir).pack(side=tk.LEFT, padx=(0, 15))

        ttk.Label(dir_frame, text="Browser:").pack(side=tk.LEFT)
        self.mode_var = tk.StringVar(value="Main Chrome (Your Logins & Cookies)")
        self.cmb_mode = ttk.Combobox(
            dir_frame,
            textvariable=self.mode_var,
            values=list(self._mode_label_to_key.keys()),
            state="readonly",
            width=33,
        )
        self.cmb_mode.pack(side=tk.LEFT, padx=8)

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
        
        self.tree_item_map = {} # Maps transaction sequence to tree item ID
        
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
        
    def launch_browser(self):
        if self.browser_manager and self.browser_manager.is_alive():
            messagebox.showinfo("Info", "Browser is already running.")
            return
            
        self._last_error = None
        self._hide_debug_banner()
        for q in (self.gui_msg_queue, self.gui_queue):
            while True:
                try:
                    q.get_nowait()
                except queue.Empty:
                    break
        self.btn_launch.config(state=tk.DISABLED)
        self.cmb_mode.config(state=tk.DISABLED)
        self.lbl_browser_status.config(text="Browser: Starting...", fg="#ff9800")
        
        base_dir = self.dir_var.get()
        selected_mode = self._mode_label_to_key.get(self.mode_var.get(), "main_chrome")
        try:
            self.storage = StorageManager(base_dir)
        except OSError as exc:
            self._last_error = f"Failed to initialize storage: {exc}"
            self.lbl_browser_status.config(text="Browser: Storage ERROR", fg="#f44336")
            self.lbl_stats.config(text=f"Error: {self._last_error}")
            self.btn_launch.config(state=tk.NORMAL)
            self.cmb_mode.config(state="readonly")
            return
        self.recorder = NetworkRecorder(self.storage, self.gui_queue)
        self.browser_manager = BrowserManager(self.recorder, self.gui_msg_queue, browser_mode=selected_mode)
        self.browser_manager.start()
        
    def start_recording(self):
        if self.recorder:
            if self.recorder.state == CaptureState.SEALED:
                try:
                    new_storage = StorageManager(self.dir_var.get())
                except OSError as exc:
                    self._last_error = f"Failed to initialize storage: {exc}"
                    self.lbl_browser_status.config(text="Browser: Storage ERROR", fg="#f44336")
                    self.lbl_stats.config(text=f"Error: {self._last_error}")
                    return
                self.storage = new_storage
                self.recorder.prepare_next_session(new_storage)
            self._last_error = None
            self.recorder.start_recording()
            self.btn_start.config(state=tk.DISABLED)
            self.btn_stop.config(state=tk.NORMAL)
            
    def stop_recording(self):
        if self.recorder and self.recorder.recording:
            res = self.recorder.stop_recording()
            if res is not None and not res.ok:
                err_msg = "; ".join(res.storage_errors) or "Storage finalization failed"
                if self._last_error:
                    self._last_error = f"{self._last_error} | Storage error: {err_msg}"
                    self.lbl_stats.config(text=f"Error: {self._last_error}")
                else:
                    self._last_error = err_msg
                    self.lbl_browser_status.config(text="Browser: Storage ERROR", fg="#f44336")
                    self.lbl_stats.config(text=f"Storage error: {self._last_error}")
        is_alive = bool(self.browser_manager and self.browser_manager.is_alive())
        self.btn_start.config(state=tk.NORMAL if is_alive else tk.DISABLED)
        self.btn_stop.config(state=tk.DISABLED)
            
    def new_session(self):
        if self._resetting_session:
            return
        self._resetting_session = True
        self.btn_launch.config(state=tk.DISABLED)
        self.btn_start.config(state=tk.DISABLED)
        self.btn_stop.config(state=tk.DISABLED)
        self.btn_new_session.config(state=tk.DISABLED)
        self.cmb_mode.config(state=tk.DISABLED)
        recorder = self.recorder
        browser_manager = self.browser_manager
        storage = self.storage

        def wait_and_restart():
            finalize_res = None
            if recorder is not None:
                finalize_res = finalize_capture_session(
                    recorder,
                    browser_manager,
                    storage,
                    stop_browser=True,
                    join_timeout=3.0,
                )
            elif browser_manager is not None and browser_manager.is_alive():
                browser_manager.stop()
                browser_manager.join(timeout=3.0)
            try:
                self.root.after(
                    0,
                    lambda res=finalize_res, bm=browser_manager: self._reset_ui_for_new_session(res, bm),
                )
            except (RuntimeError, tk.TclError):
                pass

        threading.Thread(target=wait_and_restart, daemon=True).start()

    def _reset_ui_for_new_session(self, finalize_res=None, prev_browser_manager=None):
        self._resetting_session = False
        self.btn_new_session.config(state=tk.NORMAL)
        if finalize_res is not None and not finalize_res.ok:
            err_msg = "; ".join(finalize_res.storage_errors) or "Storage finalization failed"
            self._last_error = err_msg
            self.lbl_browser_status.config(text="Browser: Storage ERROR", fg="#f44336")
            self.lbl_stats.config(text=f"Storage error: {self._last_error}")
            self.btn_launch.config(state=tk.NORMAL)
            self.cmb_mode.config(state="readonly")
            return
        if prev_browser_manager is not None and prev_browser_manager.is_alive():
            self._last_error = "Previous browser did not exit in time; close it and retry."
            self.lbl_browser_status.config(text="Browser: Still Closing", fg="#f44336")
            self.lbl_stats.config(text=f"Error: {self._last_error}")
            self.btn_launch.config(state=tk.NORMAL)
            self.cmb_mode.config(state="readonly")
            return
        self.tree_item_map.clear()
        for item in self.tree.get_children():
            self.tree.delete(item)
        self.btn_launch.config(state=tk.NORMAL)
        self.cmb_mode.config(state="readonly")
        self.launch_browser()
        
    def poll_queues(self):
        # Poll Browser messages
        try:
            while True:
                msg = self.gui_msg_queue.get_nowait()
                if msg["type"] == "STATE":
                    state = msg["state"]
                    if state == "WAITING_FOR_CHROME_DEBUG":
                        self._show_debug_banner()
                        self.lbl_browser_status.config(text="Browser: Enable Remote Debugging in Chrome", fg="#e65100")
                        self.lbl_stats.config(
                            text=(
                                "Waiting for Chrome remote debugging...\n"
                                "Open chrome://inspect/#remote-debugging in Chrome and check 'Allow remote debugging for this browser instance'."
                            )
                        )
                    elif state == "CONNECTING_CHROME":
                        self._show_debug_banner()
                        self.lbl_browser_status.config(text="Browser: Click 'Allow' in Chrome...", fg="#ff9800")
                        self.lbl_stats.config(text="Connecting to Chrome... If Chrome prompts 'Allow remote debugging?', click Allow.")
                    elif state == "READY":
                        self._last_error = None
                        self._hide_debug_banner()
                        self.lbl_browser_status.config(text="Browser: Running", fg="#4caf50")
                        self.btn_start.config(state=tk.NORMAL)
                        if not self.recorder or not self.recorder.recording:
                            self.lbl_stats.config(text="Browser attached and ready. Click 'Start Recording' to capture traffic.")
                    elif state == "ERROR":
                        self._hide_debug_banner()
                        self._last_error = msg.get("error") or "Browser error"
                        self.lbl_browser_status.config(text="Browser: ERROR", fg="#f44336")
                        self.lbl_stats.config(text=f"Error: {self._last_error}")
                        if not self._resetting_session:
                            self.btn_launch.config(state=tk.NORMAL)
                            self.cmb_mode.config(state="readonly")
                            self.stop_recording()
                            self.btn_start.config(state=tk.DISABLED)
                    elif state == "CLOSED":
                        self._hide_debug_banner()
                        if self._resetting_session:
                            continue
                        if not self._last_error:
                            self.lbl_browser_status.config(text="Browser: CLOSED", fg="#f44336")
                        self.btn_launch.config(state=tk.NORMAL)
                        self.cmb_mode.config(state="readonly")
                        self.stop_recording()
                        self.btn_start.config(state=tk.DISABLED)
        except queue.Empty:
            pass

        # Poll Network events
        updates = 0
        txn_updates = 0
        try:
            while updates < 100:
                event: GUIEvent = self.gui_queue.get_nowait()
                if not isinstance(event, dict):
                    txn_updates += 1
                self.handle_gui_event(event)
                updates += 1
        except queue.Empty:
            pass
        finally:
            if txn_updates > 0 and self.storage and not self._last_error:
                self.update_stats()
            self.root.after(50, self.poll_queues)
            
    def handle_gui_event(self, event):
        # Handle dictionary events (e.g. {"type": "COMPLETED"} or {"type": "WS_UPDATED"})
        if isinstance(event, dict):
            return
            
        txn = event.transaction
        seq = f"{txn.sequence:06d}"
        time_str = txn.request_time.split('T')[-1][:12]
        
        if event.type == "STARTED":
            tags = ('evenrow',) if txn.sequence % 2 == 0 else ('oddrow',)
            item = self.tree.insert("", "end", values=(
                seq, time_str, txn.resource_type, txn.method,
                "(pending)", "", txn.url
            ), tags=tags)
            self.tree_item_map[txn.sequence] = item
            
            # Auto-truncate UI tree to avoid memory bloat
            if len(self.tree_item_map) > 2000:
                oldest_seq = min(self.tree_item_map.keys())
                oldest_item = self.tree_item_map.pop(oldest_seq)
                if self.tree.exists(oldest_item):
                    self.tree.delete(oldest_item)

        elif event.type in ["UPDATED", "COMPLETED", "FAILED"]:
            item = self.tree_item_map.get(txn.sequence)
            if item and self.tree.exists(item):
                size_str = ""
                if txn.resource:
                    size_str = f"{txn.resource.size} B"
                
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
            
    def update_stats(self):
        if self.storage:
            with self.storage.lock:
                s = dict(self.storage.stats)
            mb_saved = s['bytes_saved'] / (1024 * 1024)
            txt = (f"Requests: {s['requests']:<8} Responses: {s['responses']:<8} Failed: {s['failed']:<8} Saved Data: {mb_saved:.2f} MB\n"
                   f"HTML: {s['html']:<12} JS: {s['js']:<15} CSS: {s['css']:<14} JSON: {s['json']:<12}\n"
                   f"Images: {s['images']:<10} Fonts: {s['fonts']:<12} Media: {s['media']:<12} Other: {s['other']:<11}")
            self.lbl_stats.config(text=txt)

    def on_closing(self):
        if self.recorder is not None:
            res = finalize_capture_session(
                self.recorder,
                self.browser_manager,
                self.storage,
                stop_browser=True,
                join_timeout=1.0,
            )
            if not res.ok:
                logger.error(
                    "Storage finalization failed on close: %s",
                    "; ".join(res.storage_errors),
                )
        elif self.browser_manager and self.browser_manager.is_alive():
            self.browser_manager.stop()
            self.browser_manager.join(timeout=1.0)
        self.root.destroy()
