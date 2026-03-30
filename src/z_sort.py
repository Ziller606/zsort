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

from config import load_config, save_config, clear_config, DEFAULT_EXTENSION_MAP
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

    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.title('z-sort')
        self.root.geometry('500x300')
        self.root.resizable(False, False)
        # Use a modern theme if available
        style = ttk.Style()
        style.theme_use('default')
        
        self.root.withdraw()

        self.sorter: FileSorter | None = None
        self._stop_event = threading.Event()
        self._ui_update_thread: threading.Thread | None = None

        # Status variables for UI
        self.status_var = tk.StringVar(value="Status: Idle")
        self.path_var = tk.StringVar(value="Watching: None")

        self.tray_icon: Icon | None = None
        self.tray_thread = threading.Thread(target=self._run_tray, daemon=True)
        self.tray_thread.start()

        self.config = load_config()
        directory = self.config.get('directory')
        
        # Check if onboarding is needed
        if not self.config.get('onboarding_done', False):
            self._show_onboarding()
        elif directory:
            self._start_sorting(Path(directory))
            self._show_welcome_greeting()
        else:
            self._show_wizard()

        self.root.protocol('WM_DELETE_WINDOW', self._hide_window)
        
        # Start UI update loop
        self._start_ui_updates()

    def _show_welcome_greeting(self) -> None:
        """Show a brief, adaptive greeting based on folder state, then hide."""
        self.root.deiconify()
        for widget in self.root.winfo_children():
            widget.destroy()
        
        tk.Label(self.root, text='z-sort ⚡', font=('Arial', 20, 'bold'), fg='#0078d4').pack(pady=20)
        
        # Count files in root
        messy_count = 0
        if self.sorter:
            try:
                messy_count = sum(1 for f in self.sorter.directory.iterdir() if f.is_file())
            except Exception:
                pass
        
        if messy_count > 0:
            msg = f"Welcome back! I see you've been busy making a mess again.\n\nFound {messy_count} files for me to clean up. Getting to work..."
        else:
            msg = "Welcome back! Everything looks suspiciously clean...\n\nYou're doing my job for me, aren't you? I'll be in the tray if you need me."
        
        tk.Label(self.root, text=msg, font=('Arial', 11), wraplength=400).pack(pady=10)
        
        countdown_var = tk.StringVar(value="Hiding in 8...")
        tk.Label(self.root, textvariable=countdown_var, font=('Arial', 9, 'italic'), fg='grey').pack(side='bottom', pady=10)

        def update_countdown(remaining):
            if remaining > 0:
                countdown_var.set(f"Hiding in {remaining}...")
                self.root.after(1000, lambda: update_countdown(remaining - 1))
            else:
                self._hide_window()
        
        self.root.after(1000, lambda: update_countdown(7))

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
        
        tk.Label(self.root, text='z-sort ⚡', font=('Arial', 16, 'bold')).pack(pady=10)
        
        info_frame = tk.Frame(self.root)
        info_frame.pack(pady=10, padx=20, fill='x')
        
        tk.Label(info_frame, textvariable=self.path_var, font=('Arial', 10), wraplength=450, justify='left').pack(anchor='w')
        tk.Label(info_frame, textvariable=self.status_var, fg='#0078d4', font=('Arial', 10, 'italic')).pack(anchor='w')

        btn_frame = tk.Frame(self.root)
        btn_frame.pack(pady=20)
        
        if not self.config.get('directory'):
            tk.Button(btn_frame, text='Setup: Choose Directory', command=self._choose_directory, bg='#28a745', fg='white', font=('Arial', 10, 'bold'), padx=10).pack()
        else:
            tk.Button(btn_frame, text='Change Dir', command=self._choose_directory).pack(side='left', padx=10)
            tk.Button(btn_frame, text='Settings', command=self._show_settings).pack(side='left', padx=10)
            tk.Button(btn_frame, text='About', command=self._show_about).pack(side='left', padx=10)
            tk.Button(btn_frame, text='Stop & Exit', command=self._quit, bg='#dc3545', fg='white', padx=5).pack(side='left', padx=10)
        
        # Signature
        tk.Label(self.root, text="By Zeno ❤️", font=('Arial', 8, 'italic'), fg='grey').place(relx=0.02, rely=0.98, anchor='sw')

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

    def _choose_directory(self) -> None:
        path = filedialog.askdirectory()
        if path:
            self.config['directory'] = path
            save_config(self.config)
            self._start_sorting(Path(path))
            self._show_wizard() # Refresh UI
            notification.notify(title='z-sort', message=f'Now organizing: {path}')

    def _start_sorting(self, path: Path) -> None:
        if self.sorter is not None:
            self.sorter.stop()
        
        # Load map from config or use default
        ext_map = self.config.get('extension_map')
        self.sorter = FileSorter(directory=path, extension_map=ext_map, wait_seconds=3)
        self.sorter.on_move_complete = self._on_file_moved
        self.sorter.start()

    def _on_file_moved(self) -> None:
        """Update global stats when a file is moved."""
        if 'stats' not in self.config:
            self.config['stats'] = {'total_cleaned': 0}
        self.config['stats']['total_cleaned'] += 1
        save_config(self.config)

    def _show_settings(self) -> None:
        """Show advanced dashboard to manage extension mappings."""
        settings_win = tk.Toplevel(self.root)
        settings_win.title("z-sort Advanced Settings")
        settings_win.geometry("600x650")
        settings_win.resizable(False, False)
        
        top_frame = tk.Frame(settings_win)
        top_frame.pack(fill='x', padx=20, pady=10)
        tk.Label(top_frame, text="Current Extension Mappings", font=('Arial', 12, 'bold')).pack(side='left')
        
        # Table for current mappings
        table_frame = tk.Frame(settings_win)
        table_frame.pack(fill='both', expand=True, padx=20, pady=5)
        
        tree = ttk.Treeview(table_frame, columns=('Extension', 'Folder'), show='headings', height=10)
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
            # Flatten map for table display
            flattened = []
            for cat, exts in curr_map.items():
                for ext in exts:
                    flattened.append((ext, cat))
            for ext, cat in sorted(flattened):
                tree.insert('', tk.END, values=(f".{ext}", cat))
        
        refresh_table()

        # Add New Interface
        add_frame = tk.LabelFrame(settings_win, text="Add / Modify Rule", padx=15, pady=15)
        add_frame.pack(fill='x', padx=20, pady=15)
        
        tk.Label(add_frame, text="Extension (e.g. .csv):").grid(row=0, column=0, sticky='w', pady=5)
        ext_entry = tk.Entry(add_frame, width=15)
        ext_entry.grid(row=0, column=1, sticky='w', pady=5, padx=5)
        
        tk.Label(add_frame, text="Folder Category:").grid(row=1, column=0, sticky='w', pady=5)
        categories = list(self.config.get('extension_map', {}).keys())
        cat_combo = ttk.Combobox(add_frame, values=categories, width=20)
        cat_combo.grid(row=1, column=1, sticky='w', pady=5, padx=5)
        tk.Label(add_frame, text="(Select existing or type new name)", font=('Arial', 8, 'italic'), fg='grey').grid(row=1, column=2, sticky='w')

        def add_rule():
            ext = ext_entry.get().strip().lower().lstrip('.')
            cat = cat_combo.get().strip()
            if not ext or not cat:
                messagebox.showwarning("Incomplete", "Please provide both an extension and a folder name.")
                return
            
            # Normalization: Detect near-misses for existing folders
            lower_cat = cat.lower()
            for existing_cat in list(self.config['extension_map'].keys()):
                if existing_cat.lower() == lower_cat:
                    cat = existing_cat # Use already-existing name (Videos over video)
                    break
            
            curr_map = self.config.get('extension_map', {})
            # Remove extension from any other categories it might be in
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
            messagebox.showinfo("Success", f"All .{ext} files will now be moved to '{cat}'")

        tk.Button(add_frame, text="Apply Rule / Add", command=add_rule, bg='#28a745', fg='white', padx=15).grid(row=2, column=0, columnspan=2, pady=15)

        # Footer buttons
        control_frame = tk.Frame(settings_win)
        control_frame.pack(fill='x', padx=20, pady=10)
        
        def reset_defaults():
            if messagebox.askyesno("Reset", "Restore extension map to original defaults?"):
                self.config['extension_map'] = DEFAULT_EXTENSION_MAP.copy()
                save_config(self.config)
                if self.sorter:
                    self.sorter.extension_map = self.config['extension_map']
                refresh_table()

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

        tk.Button(control_frame, text="Delete Selected", command=tree.selection() and delete_selected or (lambda: None), fg='#dc3545').pack(side='left')
        
        # Startup Toggle
        startup_var = tk.BooleanVar(value=self.config.get('run_at_startup', False))
        def toggle_startup():
            val = startup_var.get()
            self.config['run_at_startup'] = val
            save_config(self.config)
            self._update_autostart_file(val)

        tk.Checkbutton(control_frame, text="Launch z-sort on system startup (Linux)", 
                       variable=startup_var, command=toggle_startup).pack(side='left', padx=20)
        
        tk.Button(control_frame, text="Reset to Defaults", command=reset_defaults).pack(side='right')

    def _show_onboarding(self) -> None:
        """Show a humorous onboarding experience for the digitally messy."""
        self.root.deiconify()
        for widget in self.root.winfo_children():
            widget.destroy()

        # Container for the 'slides'
        slide_frame = tk.Frame(self.root, padx=30, pady=20)
        slide_frame.pack(fill='both', expand=True)

        title_lbl = tk.Label(slide_frame, text="Welcome to z-sort 🧹", font=('Arial', 18, 'bold'), fg='#0078d4')
        title_lbl.pack(pady=10)

        desc_var = tk.StringVar()
        desc_lbl = tk.Label(slide_frame, textvariable=desc_var, font=('Arial', 11), wraplength=400, justify='center', height=6)
        desc_lbl.pack(pady=15)

        # Onboarding content
        slides = [
            ("Look, let's be honest. Your Downloads folder is a digital crime scene.\n\nI'm the janitor. I don't ask questions about why you have 400 unnamed PDFs, I just put them in the garbage... I mean, in 'Documents'."),
            ("I follow the '3-Second Rule'.\n\nI won't touch your files until they stop growing for 3 whole seconds. I'm not lazy, I'm just making sure you're not moving a half-baked potato."),
            ("Lastly, I'm a tray-dweller. When I'm done, I'll hide in your system tray.\n\nNo, I won't watch you through your webcam while you sleep. Janitors have lives too, you know.")
        ]
        self._curr_slide = 0
        desc_var.set(slides[self._curr_slide])

        def next_slide():
            self._curr_slide += 1
            if self._curr_slide < len(slides):
                desc_var.set(slides[self._curr_slide])
                if self._curr_slide == len(slides) - 1:
                    next_btn.config(text="Alright, Sort My Life Out!", bg='#28a745', fg='white')
            else:
                # Onboarding complete
                self.config['onboarding_done'] = True
                save_config(self.config)
                self._show_wizard()

        next_btn = tk.Button(slide_frame, text="Tell Me More", command=next_slide, font=('Arial', 10, 'bold'), padx=20, pady=5)
        next_btn.pack(pady=10)
        
        # Signature
        tk.Label(self.root, text="By Zeno ❤️", font=('Arial', 8, 'italic'), fg='grey').place(relx=0.02, rely=0.98, anchor='sw')

    def _show_about(self) -> None:
        """Show the About dialog with Janitor's Statistics."""
        about_win = tk.Toplevel(self.root)
        about_win.title("About z-sort")
        about_win.geometry("400x350")
        about_win.resizable(False, False)
        
        tk.Label(about_win, text="z-sort ⚡", font=('Arial', 20, 'bold'), fg='#0078d4').pack(pady=15)
        tk.Label(about_win, text="Version 1.0.0", font=('Arial', 9, 'italic')).pack()
        
        tk.Label(about_win, text="\nThe Digital Janitor for the Messy.\nDesigned and Built by Zeno.", font=('Arial', 11), wraplength=350).pack(pady=10)

        # Janitor's Report (Stats)
        stats_frame = tk.LabelFrame(about_win, text="Janitor's Report", padx=10, pady=10)
        stats_frame.pack(fill='x', padx=30, pady=10)
        
        cleaned = self.config.get('stats', {}).get('total_cleaned', 0)
        tk.Label(stats_frame, text=f"Total Files Cleaned: {cleaned}", font=('Arial', 10, 'bold'), fg='#28a745').pack()
        tk.Label(stats_frame, text="Status: Helping you live better.", font=('Arial', 8, 'italic')).pack()

        tk.Label(about_win, text="\nHello Humans! If you find me useful,\nplease consider giving me a ⭐️ on GitHub!\n", font=('Arial', 9, 'bold'), fg='#0078d4').pack(pady=5)

        tk.Label(about_win, text="Licensed under the MIT License.", font=('Arial', 8)).pack(side='bottom', pady=10)
        tk.Label(about_win, text="❤️", font=('Arial', 14), fg='#dc3545').pack(side='bottom')

    def _create_icon_image(self) -> Image.Image:
        size = 64
        img = Image.new('RGBA', (size, size), (0,0,0,0))
        d = ImageDraw.Draw(img)
        d.rectangle([(8, 22), (56, 54)], fill=(240, 173, 78, 255), outline='black')
        d.rectangle([(8, 10), (32, 30)], fill=(250, 189, 96, 255), outline='black')
        return img

    def _run_tray(self) -> None:
        image = self._create_icon_image()
        menu = Menu(
            MenuItem('Open z-sort', self._show_window, default=True),
            MenuItem('Advanced Settings', self._show_settings),
            MenuItem('About z-sort...', self._show_about),
            MenuItem('View Logs', lambda: os.system(f'xdg-open {LOG_FILE}' if sys.platform.startswith('linux') else f'start {LOG_FILE}')),
            MenuItem('Stop & Exit', self._quit),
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