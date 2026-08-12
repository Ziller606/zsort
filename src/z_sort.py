"""Entry point for the Python file sorter application.

This script provides a minimal graphical interface using Tkinter to let
the user choose which directory should be organized.  It stores this
selection in a JSON config file and runs a background watcher using
`watchdog` to automatically move files into type‑based folders.  A
system tray icon is provided via `pystray` so that the application can
run unobtrusively, and notifications are dispatched when sorting
begins.
"""

from __future__ import annotations

import threading
import sys
import time
import json
import logging
import os
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk

from pystray import Icon, Menu, MenuItem
from PIL import Image, ImageDraw
from plyer import notification

from config import load_config, save_config, clear_config, DEFAULT_EXTENSION_MAP, DEFAULT_EXCLUDE_PATTERNS
from file_sorter import FileSorter

# Setup logging
LOG_FILE = os.path.expanduser('~/.zsort.log')
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler(LOG_FILE),
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger(__name__)


class FileSorterApp:
    """Encapsulates the GUI, tray icon, and sorting logic."""

    ACCENT_COLOR = '#0078d4'
    SUCCESS_COLOR = '#28a745'
    WARNING_COLOR = '#ffc107'
    DANGER_COLOR = '#dc3545'
    BG_COLOR = '#f8f9fa'
    CARD_BG = '#ffffff'

    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.title('z-sort')
        self.root.geometry('550x420')
        self.root.resizable(False, False)
        self.root.configure(bg=self.BG_COLOR)
        
        style = ttk.Style()
        style.theme_use('clam')
        style.configure('TButton', padding=6)
        style.configure('Accent.TButton', background=self.ACCENT_COLOR, foreground='white')
        style.configure('Success.TButton', background=self.SUCCESS_COLOR)
        style.configure('TFrame', background=self.BG_COLOR)
        style.configure('Card.TFrame', background=self.CARD_BG)
        
        self.root.withdraw()

        self.sorter: FileSorter | None = None
        self._stop_event = threading.Event()
        self._ui_update_thread: threading.Thread | None = None

        self.status_var = tk.StringVar(value="Status: Idle")
        self.path_var = tk.StringVar(value="Watching: None")
        self.paused_var = tk.BooleanVar(value=False)
        
        self._activity_log: list[str] = []
        self._activity_log_lock = threading.Lock()
        self._log_text_widget: scrolledtext.ScrolledText | None = None

        self.tray_icon: Icon | None = None
        self.tray_thread = threading.Thread(target=self._run_tray, daemon=True)
        self.tray_thread.start()

        self.config = load_config()
        directory = self.config.get('directory')
        
        self.paused_var.set(not self.config.get('sorting_enabled', True))
        
        if not self.config.get('onboarding_done', False):
            self._show_onboarding()
        elif directory:
            self._start_sorting(Path(directory))
            self._show_welcome_greeting()
        else:
            self._show_wizard()

        self.root.protocol('WM_DELETE_WINDOW', self._hide_window)
        
        self._start_ui_updates()

    def _show_welcome_greeting(self) -> None:
        """Show a brief, adaptive greeting based on folder state, then hide."""
        self.root.deiconify()
        for widget in self.root.winfo_children():
            widget.destroy()
        
        main_frame = tk.Frame(self.root, bg=self.BG_COLOR)
        main_frame.pack(fill='both', expand=True, padx=20, pady=20)
        
        tk.Label(main_frame, text='z-sort ⚡', font=('Arial', 22, 'bold'), fg=self.ACCENT_COLOR, 
                bg=self.BG_COLOR).pack(pady=15)
        
        messy_count = 0
        if self.sorter:
            try:
                messy_count = sum(1 for f in self.sorter.directory.iterdir() if f.is_file())
            except Exception:
                pass
        
        if self.paused_var.get():
            msg = "Welcome back! Sorting is currently paused.\n\nClick the tray icon to resume when you're ready."
        elif messy_count > 0:
            msg = f"Welcome back! Found {messy_count} files to organize.\n\n🛡️ Downloads are protected - I'll wait for them to finish."
        else:
            msg = "Welcome back! Everything looks clean.\n\nI'll be in the tray if you need me."
        
        tk.Label(main_frame, text=msg, font=('Arial', 11), wraplength=420, bg=self.BG_COLOR).pack(pady=15)
        
        countdown_var = tk.StringVar(value="Hiding in 5...")
        tk.Label(main_frame, textvariable=countdown_var, font=('Arial', 9, 'italic'), fg='grey', 
                bg=self.BG_COLOR).pack(side='bottom', pady=10)

        def update_countdown(remaining):
            if remaining > 0:
                countdown_var.set(f"Hiding in {remaining}...")
                self.root.after(1000, lambda: update_countdown(remaining - 1))
            else:
                self._hide_window()
        
        self.root.after(1000, lambda: update_countdown(4))

    def _update_autostart_file(self, enabled: bool) -> None:
        """Create or remove the .desktop file in ~/.config/autostart for Linux."""
        autostart_dir = os.path.expanduser('~/.config/autostart')
        desktop_file = os.path.join(autostart_dir, 'z-sort.desktop')
        
        if not enabled:
            if os.path.exists(desktop_file):
                os.remove(desktop_file)
            return
        
        # Ensure directory exists
        os.makedirs(autostart_dir, exist_ok=True)
        
        # Get paths for the current python interpreter and this script
        python_path = sys.executable
        script_path = os.path.abspath(__file__)
        
        content = f"""[Desktop Entry]
Type=Application
Exec={python_path} {script_path}
Hidden=false
NoDisplay=false
X-GNOME-Autostart-enabled=true
Name=z-sort
Comment=Automatic file organization for the digitally messy.
Icon=folder
Categories=Utility;
"""
        try:
            with open(desktop_file, 'w', encoding='utf-8') as f:
                f.write(content)
            logger.info("Successfully created autostart desktop file.")
        except Exception as e:
            logger.error(f"Failed to create autostart file: {e}")

    def _show_wizard(self) -> None:
        """Display the main UI controls."""
        self.root.deiconify()
        for widget in self.root.winfo_children():
            widget.destroy()
        
        main_frame = tk.Frame(self.root, bg=self.BG_COLOR)
        main_frame.pack(fill='both', expand=True, padx=15, pady=10)
        
        header_frame = tk.Frame(main_frame, bg=self.BG_COLOR)
        header_frame.pack(fill='x', pady=(0, 10))
        
        tk.Label(header_frame, text='z-sort', font=('Arial', 20, 'bold'), fg=self.ACCENT_COLOR, bg=self.BG_COLOR).pack(side='left')
        tk.Label(header_frame, text='⚡', font=('Arial', 18), bg=self.BG_COLOR).pack(side='left', padx=5)
        
        if not self.config.get('directory'):
            setup_frame = tk.Frame(main_frame, bg=self.CARD_BG, relief='flat', bd=1)
            setup_frame.pack(fill='both', expand=True, pady=20)
            
            tk.Label(setup_frame, text="Welcome! Let's get you set up.", font=('Arial', 14), bg=self.CARD_BG).pack(pady=30)
            tk.Label(setup_frame, text="Choose a directory to organize\n(e.g., your Downloads folder)", font=('Arial', 10), bg=self.CARD_BG, fg='grey').pack(pady=10)
            
            tk.Button(setup_frame, text='Choose Directory', command=self._choose_directory, 
                     bg=self.SUCCESS_COLOR, fg='white', font=('Arial', 11, 'bold'), 
                     padx=20, pady=8, relief='flat', cursor='hand2').pack(pady=20)
        else:
            status_card = tk.Frame(main_frame, bg=self.CARD_BG, relief='solid', bd=1)
            status_card.pack(fill='x', pady=(0, 10))
            
            status_inner = tk.Frame(status_card, bg=self.CARD_BG)
            status_inner.pack(fill='x', padx=15, pady=12)
            
            status_left = tk.Frame(status_inner, bg=self.CARD_BG)
            status_left.pack(side='left', fill='x', expand=True)
            
            tk.Label(status_left, textvariable=self.path_var, font=('Arial', 10), 
                    bg=self.CARD_BG, wraplength=350, justify='left', anchor='w').pack(anchor='w')
            tk.Label(status_left, textvariable=self.status_var, fg=self.ACCENT_COLOR, 
                    font=('Arial', 10, 'italic'), bg=self.CARD_BG).pack(anchor='w', pady=(3, 0))
            
            status_right = tk.Frame(status_inner, bg=self.CARD_BG)
            status_right.pack(side='right')
            
            pause_btn = tk.Checkbutton(
                status_right, text="Pause", variable=self.paused_var,
                command=self._toggle_pause, font=('Arial', 9),
                bg=self.CARD_BG, activebackground=self.CARD_BG,
                selectcolor=self.WARNING_COLOR, indicatoron=True
            )
            pause_btn.pack(pady=5)
            
            btn_frame = tk.Frame(main_frame, bg=self.BG_COLOR)
            btn_frame.pack(fill='x', pady=8)
            
            btn_style = {'relief': 'flat', 'padx': 12, 'pady': 5, 'cursor': 'hand2'}
            
            tk.Button(btn_frame, text='📁 Change Directory', command=self._choose_directory, 
                     bg='#e9ecef', **btn_style).pack(side='left', padx=(0, 8))
            tk.Button(btn_frame, text='⚙️ Settings', command=self._show_settings, 
                     bg='#e9ecef', **btn_style).pack(side='left', padx=(0, 8))
            tk.Button(btn_frame, text='ℹ️ About', command=self._show_about, 
                     bg='#e9ecef', **btn_style).pack(side='left', padx=(0, 8))
            tk.Button(btn_frame, text='Exit', command=self._quit, 
                     bg=self.DANGER_COLOR, fg='white', **btn_style).pack(side='right')
            
            log_frame = tk.LabelFrame(main_frame, text="Activity Log", font=('Arial', 9), 
                                      bg=self.BG_COLOR, fg='grey', padx=5, pady=5)
            log_frame.pack(fill='both', expand=True, pady=(10, 0))
            
            self._log_text_widget = scrolledtext.ScrolledText(
                log_frame, height=8, font=('Consolas', 9), wrap=tk.WORD,
                bg='#1e1e1e', fg='#d4d4d4', insertbackground='white',
                state='disabled', relief='flat'
            )
            self._log_text_widget.pack(fill='both', expand=True)
            
            with self._activity_log_lock:
                if self._activity_log:
                    self._log_text_widget.configure(state='normal')
                    for entry in self._activity_log:
                        self._log_text_widget.insert(tk.END, entry + "\n")
                    self._log_text_widget.see(tk.END)
                    self._log_text_widget.configure(state='disabled')
        
        footer = tk.Frame(main_frame, bg=self.BG_COLOR)
        footer.pack(fill='x', side='bottom', pady=(10, 0))
        tk.Label(footer, text="By Zeno ❤️", font=('Arial', 8, 'italic'), fg='grey', bg=self.BG_COLOR).pack(side='left')

    def _start_ui_updates(self) -> None:
        """Start a background thread to update UI status labels."""
        def update_loop():
            while not self._stop_event.is_set():
                if self.sorter:
                    count = self.sorter.pending_count
                    status = f"Status: Processing ({count} files in queue)" if count > 0 else "Status: Waiting (All sorted)"
                    self.status_var.set(status)
                    self.path_var.set(f"Watching: {self.sorter.directory}")
                else:
                    self.status_var.set("Status: Not Configured")
                    self.path_var.set("Watching: None")
                time.sleep(1)

        self._ui_update_thread = threading.Thread(target=update_loop, daemon=True)
        self._ui_update_thread.start()

    def _add_activity(self, message: str) -> None:
        """Add a message to the activity log."""
        timestamp = time.strftime("%H:%M:%S")
        entry = f"[{timestamp}] {message}"
        with self._activity_log_lock:
            self._activity_log.append(entry)
            if len(self._activity_log) > 100:
                self._activity_log = self._activity_log[-100:]
        
        if self._log_text_widget:
            try:
                self._log_text_widget.configure(state='normal')
                self._log_text_widget.insert(tk.END, entry + "\n")
                self._log_text_widget.see(tk.END)
                self._log_text_widget.configure(state='disabled')
            except tk.TclError:
                pass

    def _choose_directory(self) -> None:
        path = filedialog.askdirectory()
        if path:
            self.config['directory'] = path
            save_config(self.config)
            self._start_sorting(Path(path))
            self._show_wizard()
            notification.notify(title='z-sort', message=f'Now organizing: {path}')
            self._add_activity(f"Started watching: {path}")

    def _start_sorting(self, path: Path) -> None:
        if self.sorter is not None:
            self.sorter.stop()
        
        ext_map = self.config.get('extension_map')
        exclude_patterns = self.config.get('exclude_patterns', [])
        wait_seconds = self.config.get('wait_seconds', 5)
        sort_folders = self.config.get('sort_folders', True)
        notifications_enabled = self.config.get('notifications_enabled', True)
        
        self.sorter = FileSorter(
            directory=path,
            extension_map=ext_map,
            wait_seconds=wait_seconds,
            exclude_patterns=exclude_patterns,
            sort_folders=sort_folders,
            notifications_enabled=notifications_enabled,
        )
        self.sorter.on_move_complete = self._on_file_moved
        self.sorter.on_file_skipped = self._on_file_skipped
        self.sorter.on_status_change = self._on_status_change
        self.sorter.on_notification = self._show_notification
        self.sorter.start()
        
        if self.paused_var.get():
            self.sorter.pause()

    def _show_notification(self, title: str, message: str) -> None:
        """Show desktop notification."""
        if self.config.get('notifications_enabled', True):
            try:
                notification.notify(title=f'z-sort: {title}', message=message, timeout=3)
            except Exception as e:
                logger.debug(f"Notification failed: {e}")

    def _on_file_skipped(self, file_path, reason: str) -> None:
        """Called when a file is skipped (download or excluded)."""
        self._add_activity(f"Skipped: {file_path.name} ({reason})")

    def _on_status_change(self, message: str) -> None:
        """Called when sorter status changes."""
        self._add_activity(message)

    def _toggle_pause(self) -> None:
        """Toggle pause state."""
        if self.sorter is None:
            return
        
        if self.paused_var.get():
            self.sorter.pause()
            self.config['sorting_enabled'] = False
            self._add_activity("Sorting paused by user")
        else:
            self.sorter.resume()
            self.config['sorting_enabled'] = True
            self._add_activity("Sorting resumed by user")
        save_config(self.config)

    def _on_file_moved(self, filename: str = "", category: str = "", is_folder: bool = False) -> None:
        """Update global stats when a file or folder is moved."""
        if 'stats' not in self.config:
            self.config['stats'] = {'total_cleaned': 0, 'folders_cleaned': 0}
        
        if is_folder:
            self.config['stats']['folders_cleaned'] = self.config['stats'].get('folders_cleaned', 0) + 1
            if filename:
                self._add_activity(f"📁 Sorted folder: {filename} → {category}/")
        else:
            self.config['stats']['total_cleaned'] += 1
            if filename:
                self._add_activity(f"📄 Sorted: {filename} → {category}/")
        
        save_config(self.config)

    def _show_settings(self) -> None:
        """Show advanced dashboard to manage extension mappings and safety settings."""
        settings_win = tk.Toplevel(self.root)
        settings_win.title("z-sort Settings")
        settings_win.geometry("650x750")
        settings_win.resizable(False, False)
        settings_win.configure(bg=self.BG_COLOR)
        
        notebook = ttk.Notebook(settings_win)
        notebook.pack(fill='both', expand=True, padx=10, pady=10)
        
        # === Tab 1: Extension Mappings ===
        ext_tab = tk.Frame(notebook, bg=self.BG_COLOR)
        notebook.add(ext_tab, text="📁 Extension Mappings")
        
        table_frame = tk.Frame(ext_tab, bg=self.BG_COLOR)
        table_frame.pack(fill='both', expand=True, padx=15, pady=10)
        
        tree = ttk.Treeview(table_frame, columns=('Extension', 'Folder'), show='headings', height=12)
        tree.heading('Extension', text='Extension')
        tree.heading('Folder', text='Target Folder')
        tree.column('Extension', width=150)
        tree.column('Folder', width=300)
        
        scrollbar = ttk.Scrollbar(table_frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scrollbar.set)
        
        tree.pack(side='left', fill='both', expand=True)
        scrollbar.pack(side='right', fill='y')
        
        def refresh_table():
            for item in tree.get_children():
                tree.delete(item)
            curr_map = self.config.get('extension_map', {})
            flattened = []
            for cat, exts in curr_map.items():
                for ext in exts:
                    flattened.append((ext, cat))
            for ext, cat in sorted(flattened):
                tree.insert('', tk.END, values=(f".{ext}", cat))
        
        refresh_table()

        add_frame = tk.LabelFrame(ext_tab, text="Add / Modify Rule", padx=15, pady=10, bg=self.BG_COLOR)
        add_frame.pack(fill='x', padx=15, pady=10)
        
        tk.Label(add_frame, text="Extension:", bg=self.BG_COLOR).grid(row=0, column=0, sticky='w', pady=5)
        ext_entry = tk.Entry(add_frame, width=12)
        ext_entry.grid(row=0, column=1, sticky='w', pady=5, padx=5)
        
        tk.Label(add_frame, text="Folder:", bg=self.BG_COLOR).grid(row=0, column=2, sticky='w', pady=5, padx=(15, 0))
        categories = list(self.config.get('extension_map', {}).keys())
        cat_combo = ttk.Combobox(add_frame, values=categories, width=18)
        cat_combo.grid(row=0, column=3, sticky='w', pady=5, padx=5)

        def add_rule():
            ext = ext_entry.get().strip().lower().lstrip('.')
            cat = cat_combo.get().strip()
            if not ext or not cat:
                messagebox.showwarning("Incomplete", "Provide both extension and folder.")
                return
            
            lower_cat = cat.lower()
            for existing_cat in list(self.config['extension_map'].keys()):
                if existing_cat.lower() == lower_cat:
                    cat = existing_cat
                    break
            
            curr_map = self.config.get('extension_map', {})
            for c in curr_map:
                if ext in curr_map[c]:
                    curr_map[c].remove(ext)
            
            if cat not in curr_map:
                curr_map[cat] = []
            if ext not in curr_map[cat]:
                curr_map[cat].append(ext)
            
            save_config(self.config)
            if self.sorter:
                self.sorter.extension_map = curr_map
            
            ext_entry.delete(0, tk.END)
            refresh_table()
            self._add_activity(f"Added rule: .{ext} → {cat}/")

        tk.Button(add_frame, text="Add Rule", command=add_rule, bg=self.SUCCESS_COLOR, fg='white', 
                 relief='flat', padx=10).grid(row=0, column=4, padx=10)

        ext_btn_frame = tk.Frame(ext_tab, bg=self.BG_COLOR)
        ext_btn_frame.pack(fill='x', padx=15, pady=5)
        
        def delete_selected():
            selected = tree.selection()
            if not selected: return
            ext_val = tree.item(selected[0])['values'][0].lstrip('.')
            curr_map = self.config.get('extension_map', {})
            for cat in curr_map:
                if ext_val in curr_map[cat]:
                    curr_map[cat].remove(ext_val)
            save_config(self.config)
            refresh_table()
            self._add_activity(f"Removed rule for .{ext_val}")

        def reset_ext_defaults():
            if messagebox.askyesno("Reset", "Restore extension mappings to defaults?"):
                self.config['extension_map'] = DEFAULT_EXTENSION_MAP.copy()
                save_config(self.config)
                if self.sorter:
                    self.sorter.extension_map = self.config['extension_map']
                refresh_table()
                self._add_activity("Reset extension mappings to defaults")

        tk.Button(ext_btn_frame, text="Delete Selected", command=delete_selected, 
                 fg=self.DANGER_COLOR, relief='flat').pack(side='left')
        tk.Button(ext_btn_frame, text="Reset to Defaults", command=reset_ext_defaults, 
                 relief='flat').pack(side='right')
        
        # === Tab 2: Safety Settings ===
        safety_tab = tk.Frame(notebook, bg=self.BG_COLOR)
        notebook.add(safety_tab, text="🛡️ Download Protection")
        
        safety_info = tk.Frame(safety_tab, bg=self.CARD_BG, relief='solid', bd=1)
        safety_info.pack(fill='x', padx=15, pady=15)
        
        tk.Label(safety_info, text="Download Protection", font=('Arial', 12, 'bold'), 
                bg=self.CARD_BG, fg=self.ACCENT_COLOR).pack(anchor='w', padx=15, pady=(15, 5))
        tk.Label(safety_info, text="z-sort automatically detects and skips files that are still downloading.\n"
                "This includes browser downloads (.crdownload, .part), torrent files, and more.",
                bg=self.CARD_BG, wraplength=550, justify='left').pack(anchor='w', padx=15, pady=(0, 15))
        
        wait_frame = tk.LabelFrame(safety_tab, text="Stability Wait Time", padx=15, pady=10, bg=self.BG_COLOR)
        wait_frame.pack(fill='x', padx=15, pady=10)
        
        tk.Label(wait_frame, text="Wait time before sorting (seconds):", bg=self.BG_COLOR).pack(side='left')
        wait_var = tk.IntVar(value=self.config.get('wait_seconds', 5))
        wait_spin = tk.Spinbox(wait_frame, from_=3, to=60, width=5, textvariable=wait_var)
        wait_spin.pack(side='left', padx=10)
        
        tk.Label(wait_frame, text="(Longer = safer for large downloads)", font=('Arial', 8, 'italic'), 
                fg='grey', bg=self.BG_COLOR).pack(side='left', padx=10)
        
        def save_wait_time():
            self.config['wait_seconds'] = wait_var.get()
            save_config(self.config)
            if self.sorter:
                self.sorter.base_wait_seconds = wait_var.get()
            self._add_activity(f"Wait time set to {wait_var.get()}s")
        
        tk.Button(wait_frame, text="Save", command=save_wait_time, relief='flat', 
                 bg='#e9ecef').pack(side='right')
        
        # Exclude patterns
        exclude_frame = tk.LabelFrame(safety_tab, text="Exclude Patterns (files that will never be sorted)", 
                                      padx=15, pady=10, bg=self.BG_COLOR)
        exclude_frame.pack(fill='both', expand=True, padx=15, pady=10)
        
        exclude_list = tk.Listbox(exclude_frame, height=6, font=('Consolas', 10))
        exclude_list.pack(fill='both', expand=True, pady=(0, 10))
        
        def refresh_exclude_list():
            exclude_list.delete(0, tk.END)
            for pattern in self.config.get('exclude_patterns', []):
                exclude_list.insert(tk.END, pattern)
        
        refresh_exclude_list()
        
        exclude_entry_frame = tk.Frame(exclude_frame, bg=self.BG_COLOR)
        exclude_entry_frame.pack(fill='x')
        
        tk.Label(exclude_entry_frame, text="Pattern:", bg=self.BG_COLOR).pack(side='left')
        exclude_entry = tk.Entry(exclude_entry_frame, width=25)
        exclude_entry.pack(side='left', padx=5)
        tk.Label(exclude_entry_frame, text="(e.g. *.log, backup_*)", font=('Arial', 8, 'italic'), 
                fg='grey', bg=self.BG_COLOR).pack(side='left', padx=5)
        
        def add_exclude():
            pattern = exclude_entry.get().strip()
            if pattern and pattern not in self.config.get('exclude_patterns', []):
                self.config['exclude_patterns'].append(pattern)
                save_config(self.config)
                if self.sorter:
                    self.sorter.exclude_patterns = self.config['exclude_patterns']
                refresh_exclude_list()
                exclude_entry.delete(0, tk.END)
                self._add_activity(f"Added exclude pattern: {pattern}")
        
        def remove_exclude():
            sel = exclude_list.curselection()
            if sel:
                pattern = exclude_list.get(sel[0])
                self.config['exclude_patterns'].remove(pattern)
                save_config(self.config)
                if self.sorter:
                    self.sorter.exclude_patterns = self.config['exclude_patterns']
                refresh_exclude_list()
                self._add_activity(f"Removed exclude pattern: {pattern}")
        
        def reset_exclude():
            self.config['exclude_patterns'] = DEFAULT_EXCLUDE_PATTERNS.copy()
            save_config(self.config)
            if self.sorter:
                self.sorter.exclude_patterns = self.config['exclude_patterns']
            refresh_exclude_list()
            self._add_activity("Reset exclude patterns to defaults")
        
        tk.Button(exclude_entry_frame, text="Add", command=add_exclude, bg=self.SUCCESS_COLOR, 
                 fg='white', relief='flat').pack(side='left', padx=5)
        tk.Button(exclude_entry_frame, text="Remove Selected", command=remove_exclude, 
                 fg=self.DANGER_COLOR, relief='flat').pack(side='left', padx=5)
        tk.Button(exclude_entry_frame, text="Reset", command=reset_exclude, relief='flat').pack(side='right')
        
        # === Tab 3: General ===
        general_tab = tk.Frame(notebook, bg=self.BG_COLOR)
        notebook.add(general_tab, text="⚙️ General")
        
        behavior_frame = tk.LabelFrame(general_tab, text="Sorting Behavior", padx=15, pady=10, bg=self.BG_COLOR)
        behavior_frame.pack(fill='x', padx=15, pady=10)
        
        sort_folders_var = tk.BooleanVar(value=self.config.get('sort_folders', True))
        def toggle_sort_folders():
            val = sort_folders_var.get()
            self.config['sort_folders'] = val
            save_config(self.config)
            if self.sorter:
                self.sorter.sort_folders = val
            self._add_activity(f"Folder sorting {'enabled' if val else 'disabled'}")

        tk.Checkbutton(behavior_frame, text="Sort folders based on their contents (keeps files together)", 
                       variable=sort_folders_var, command=toggle_sort_folders, bg=self.BG_COLOR).pack(anchor='w', pady=2)
        tk.Label(behavior_frame, text="When enabled, folders (like torrent downloads) are moved as a whole\n"
                "to the category matching their dominant file type.", 
                font=('Arial', 8, 'italic'), fg='grey', bg=self.BG_COLOR, justify='left').pack(anchor='w', padx=20)
        
        notifications_frame = tk.LabelFrame(general_tab, text="Notifications", padx=15, pady=10, bg=self.BG_COLOR)
        notifications_frame.pack(fill='x', padx=15, pady=10)
        
        notifications_var = tk.BooleanVar(value=self.config.get('notifications_enabled', True))
        def toggle_notifications():
            val = notifications_var.get()
            self.config['notifications_enabled'] = val
            save_config(self.config)
            if self.sorter:
                self.sorter.notifications_enabled = val
            self._add_activity(f"Notifications {'enabled' if val else 'disabled'}")

        tk.Checkbutton(notifications_frame, text="Show desktop notifications when files/folders are sorted", 
                       variable=notifications_var, command=toggle_notifications, bg=self.BG_COLOR).pack(anchor='w')
        
        startup_frame = tk.LabelFrame(general_tab, text="Startup", padx=15, pady=10, bg=self.BG_COLOR)
        startup_frame.pack(fill='x', padx=15, pady=10)
        
        startup_var = tk.BooleanVar(value=self.config.get('run_at_startup', False))
        def toggle_startup():
            val = startup_var.get()
            self.config['run_at_startup'] = val
            save_config(self.config)
            self._update_autostart_file(val)
            self._add_activity(f"Startup {'enabled' if val else 'disabled'}")

        tk.Checkbutton(startup_frame, text="Launch z-sort automatically on system startup (Linux)", 
                       variable=startup_var, command=toggle_startup, bg=self.BG_COLOR).pack(anchor='w')
        
        stats_frame = tk.LabelFrame(general_tab, text="Statistics", padx=15, pady=10, bg=self.BG_COLOR)
        stats_frame.pack(fill='x', padx=15, pady=10)
        
        files_cleaned = self.config.get('stats', {}).get('total_cleaned', 0)
        folders_cleaned = self.config.get('stats', {}).get('folders_cleaned', 0)
        tk.Label(stats_frame, text=f"Files sorted: {files_cleaned}", font=('Arial', 10, 'bold'), 
                fg=self.SUCCESS_COLOR, bg=self.BG_COLOR).pack(anchor='w')
        tk.Label(stats_frame, text=f"Folders sorted: {folders_cleaned}", font=('Arial', 10, 'bold'), 
                fg=self.ACCENT_COLOR, bg=self.BG_COLOR).pack(anchor='w')

    def _show_onboarding(self) -> None:
        """Show a humorous onboarding experience for the digitally messy."""
        self.root.deiconify()
        for widget in self.root.winfo_children():
            widget.destroy()

        slide_frame = tk.Frame(self.root, padx=30, pady=20, bg=self.BG_COLOR)
        slide_frame.pack(fill='both', expand=True)

        title_lbl = tk.Label(slide_frame, text="Welcome to z-sort 🧹", font=('Arial', 18, 'bold'), 
                            fg=self.ACCENT_COLOR, bg=self.BG_COLOR)
        title_lbl.pack(pady=10)

        desc_var = tk.StringVar()
        desc_lbl = tk.Label(slide_frame, textvariable=desc_var, font=('Arial', 11), wraplength=420, 
                           justify='center', height=7, bg=self.BG_COLOR)
        desc_lbl.pack(pady=15)

        slides = [
            ("Look, let's be honest. Your Downloads folder is a digital crime scene.\n\n"
             "I'm the janitor. I don't ask questions about why you have 400 unnamed PDFs, "
             "I just put them in the garbage... I mean, in 'Documents'."),
            ("🛡️ Download Protection\n\n"
             "I'm smart enough to know when you're downloading something. I won't touch "
             ".crdownload, .part files, or anything that's still growing. Your downloads are safe with me."),
            ("📁 Smart Folder Sorting\n\n"
             "Got a torrent with a movie and subtitles? A game folder with multiple files? "
             "I'll keep them together and move the whole folder to the right category."),
            ("⏸️ You're in Control\n\n"
             "Need me to back off? Hit Pause. Want notifications? Toggle them in Settings. "
             "I'm here to help, not to annoy."),
            ("Lastly, I'm a tray-dweller. When I'm done, I'll hide in your system tray.\n\n"
             "No, I won't watch you through your webcam while you sleep. Janitors have lives too, you know.")
        ]
        self._curr_slide = 0
        desc_var.set(slides[self._curr_slide])

        def next_slide():
            self._curr_slide += 1
            if self._curr_slide < len(slides):
                desc_var.set(slides[self._curr_slide])
                if self._curr_slide == len(slides) - 1:
                    next_btn.config(text="Alright, Sort My Life Out!", bg=self.SUCCESS_COLOR, fg='white')
            else:
                self.config['onboarding_done'] = True
                save_config(self.config)
                self._show_wizard()

        next_btn = tk.Button(slide_frame, text="Tell Me More", command=next_slide, font=('Arial', 10, 'bold'), 
                            padx=20, pady=5, relief='flat', cursor='hand2')
        next_btn.pack(pady=10)
        
        tk.Label(self.root, text="By Zeno ❤️", font=('Arial', 8, 'italic'), fg='grey', 
                bg=self.BG_COLOR).place(relx=0.02, rely=0.98, anchor='sw')

    def _show_about(self) -> None:
        """Show the About dialog with Janitor's Statistics."""
        about_win = tk.Toplevel(self.root)
        about_win.title("About z-sort")
        about_win.geometry("420x400")
        about_win.resizable(False, False)
        about_win.configure(bg=self.BG_COLOR)
        
        tk.Label(about_win, text="z-sort ⚡", font=('Arial', 22, 'bold'), fg=self.ACCENT_COLOR, 
                bg=self.BG_COLOR).pack(pady=15)
        tk.Label(about_win, text="Version 2.0.0", font=('Arial', 9, 'italic'), bg=self.BG_COLOR).pack()
        
        tk.Label(about_win, text="The Digital Janitor for the Messy.\nNow with Download Protection!", 
                font=('Arial', 11), wraplength=350, bg=self.BG_COLOR).pack(pady=10)

        stats_frame = tk.LabelFrame(about_win, text="Janitor's Report", padx=15, pady=15, bg=self.BG_COLOR)
        stats_frame.pack(fill='x', padx=30, pady=10)
        
        files_cleaned = self.config.get('stats', {}).get('total_cleaned', 0)
        folders_cleaned = self.config.get('stats', {}).get('folders_cleaned', 0)
        tk.Label(stats_frame, text=f"Files Sorted: {files_cleaned}", font=('Arial', 11, 'bold'), 
                fg=self.SUCCESS_COLOR, bg=self.BG_COLOR).pack()
        tk.Label(stats_frame, text=f"Folders Sorted: {folders_cleaned}", font=('Arial', 10), 
                fg=self.ACCENT_COLOR, bg=self.BG_COLOR).pack()
        
        status_msg = "Paused" if self.paused_var.get() else "Actively watching"
        tk.Label(stats_frame, text=f"Status: {status_msg}", font=('Arial', 9, 'italic'), 
                bg=self.BG_COLOR).pack()

        features_frame = tk.Frame(about_win, bg=self.BG_COLOR)
        features_frame.pack(fill='x', padx=30, pady=10)
        
        features = ["🛡️ Downloads", "📁 Folders", "🔔 Notifications", "⏸️ Pause"]
        for feature in features:
            tk.Label(features_frame, text=feature, font=('Arial', 9), bg=self.BG_COLOR, 
                    fg='grey').pack(side='left', padx=8)

        tk.Label(about_win, text="Built with ❤️ by Zeno", font=('Arial', 9, 'bold'), 
                fg=self.ACCENT_COLOR, bg=self.BG_COLOR).pack(pady=10)

        tk.Label(about_win, text="Licensed under the MIT License.", font=('Arial', 8), 
                bg=self.BG_COLOR).pack(side='bottom', pady=10)

    def _create_icon_image(self) -> Image.Image:
        size = 64
        img = Image.new('RGBA', (size, size), (0,0,0,0))
        d = ImageDraw.Draw(img)
        d.rectangle([(8, 22), (56, 54)], fill=(240, 173, 78, 255), outline='black')
        d.rectangle([(8, 10), (32, 30)], fill=(250, 189, 96, 255), outline='black')
        return img

    def _tray_toggle_pause(self) -> None:
        """Toggle pause from tray menu."""
        self.paused_var.set(not self.paused_var.get())
        self._toggle_pause()

    def _get_pause_text(self, item) -> str:
        return "Resume Sorting" if self.paused_var.get() else "Pause Sorting"

    def _run_tray(self) -> None:
        image = self._create_icon_image()
        menu = Menu(
            MenuItem('Open z-sort', self._show_window, default=True),
            MenuItem(self._get_pause_text, self._tray_toggle_pause),
            MenuItem('Settings', self._show_settings),
            MenuItem('About', self._show_about),
            MenuItem('View Logs', lambda: os.system(f'xdg-open {LOG_FILE}' if sys.platform.startswith('linux') else f'start {LOG_FILE}')),
            Menu.SEPARATOR,
            MenuItem('Exit', self._quit),
        )
        self.tray_icon = Icon('z-sort', image, 'z-sort', menu)
        self.tray_icon.run()

    def _hide_window(self) -> None:
        self.root.withdraw()

    def _show_window(self) -> None:
        self._show_wizard() # Refresh and show
        self.root.lift()

    def _quit(self) -> None:
        self._stop_event.set()
        if self.sorter:
            self.sorter.stop()
        if self.tray_icon:
            self.tray_icon.stop()
        self.root.destroy()
        sys.exit(0)

    def run(self) -> None:
        self.root.mainloop()

def main() -> None:
    app = FileSorterApp()
    app.run()

if __name__ == '__main__':
    main()