"""Core logic for the Python file sorter.

This module defines the `FileSorter` class, which watches a single directory
for new files and moves them into subdirectories based on their file
extensions.  It uses the `watchdog` library to monitor the filesystem.
"""

from __future__ import annotations

import fnmatch
import os
import shutil
import threading
import time
import logging
import re
from pathlib import Path
from typing import Callable, Dict, List, Optional, Set, Tuple

from watchdog.events import FileSystemEventHandler, FileCreatedEvent, FileMovedEvent
from watchdog.observers import Observer

logger = logging.getLogger(__name__)

DOWNLOAD_TEMP_EXTENSIONS = {
    '.crdownload',  # Chrome
    '.part',        # Firefox, wget
    '.partial',     # IE/Edge
    '.download',    # Safari, aria2
    '.tmp',         # General temp files
    '.temp',        # General temp files
    '.downloading', # Various downloaders
    '.incomplete',  # Various downloaders
    '.!ut',         # uTorrent
    '.bc!',         # BitComet
    '.aria2',       # aria2
    '.td',          # Thunder (Xunlei)
    '.td.cfg',      # Thunder config
    '.opdownload',  # Opera
    '.xlb',         # Xunlei
}

DOWNLOAD_TEMP_PATTERNS = [
    r'.*\.part\d*$',       # file.part1, file.part2, etc.
    r'.*~$',               # Backup files ending in ~
    r'^\._.*',             # macOS resource forks
    r'^\.~lock\..*#$',     # LibreOffice lock files
    r'^~\$.*',             # MS Office temp files
]


class _EventHandler(FileSystemEventHandler):
    """Internal event handler used by FileSorter."""

    def __init__(self, sorter: 'FileSorter') -> None:
        super().__init__()
        self._sorter = sorter

    def on_created(self, event: FileCreatedEvent) -> None:
        path = Path(event.src_path)
        if event.is_directory:
            self._sorter.handle_folder(path)
        else:
            self._sorter.handle_file(path)

    def on_moved(self, event: FileMovedEvent) -> None:
        path = Path(event.dest_path)
        if event.is_directory:
            self._sorter.handle_folder(path)
        else:
            self._sorter.handle_file(path)


class FileSorter:
    """Watches a directory and moves files into subfolders by type.

    Supports both automatic and manual sorting modes.
    Includes protection against moving active downloads.
    Supports sorting entire folders based on their dominant content type.
    Supports custom destination folders per category.
    """

    MIN_WAIT_SECONDS = 5
    MAX_WAIT_SECONDS = 30
    FOLDER_WAIT_SECONDS = 10
    SIZE_THRESHOLD_MB = 100

    def __init__(
        self,
        directory: Path,
        extension_map: Dict[str, List[str]],
        wait_seconds: int = 5,
        exclude_patterns: Optional[List[str]] = None,
        sort_folders: bool = True,
        notifications_enabled: bool = True,
        auto_sort: bool = False,
        destination_folders: Optional[Dict[str, Optional[str]]] = None,
        learned_extensions: Optional[Dict[str, str]] = None,
    ) -> None:
        self.directory = directory
        self.extension_map = extension_map
        self.base_wait_seconds = max(wait_seconds, self.MIN_WAIT_SECONDS)
        self.exclude_patterns = exclude_patterns or []
        self.sort_folders = sort_folders
        self.notifications_enabled = notifications_enabled
        self.auto_sort = auto_sort
        self.destination_folders = destination_folders or {}
        self.learned_extensions = learned_extensions or {}
        self._observer: Optional[Observer] = None
        
        self._paused = False
        self._paused_lock = threading.Lock()
        
        self._pending_files: Dict[Path, Tuple[int, float, float]] = {}
        self._pending_folders: Dict[Path, Tuple[float, float]] = {}
        self._ready_files: Dict[Path, str] = {}  # Files ready to sort: path -> category
        self._ready_folders: Dict[Path, str] = {}  # Folders ready to sort
        self._pending_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._monitor_thread: Optional[threading.Thread] = None
        
        self._new_files_since_notify: int = 0
        self._last_notify_time: float = 0
        self._notify_batch_delay: float = 5.0
        
        self.on_move_complete: Optional[Callable[[str, str, bool], None]] = None
        self.on_file_skipped: Optional[Callable[[Path, str], None]] = None
        self.on_status_change: Optional[Callable[[str], None]] = None
        self.on_notification: Optional[Callable[[str, str], None]] = None
        self.on_files_ready: Optional[Callable[[int], None]] = None
        self.on_unknown_file: Optional[Callable[[Path, str], None]] = None

    def start(self) -> None:
        """Start watching the directory and the stability monitor thread."""
        self._stop_event.clear()
        self._monitor_thread = threading.Thread(target=self._monitor_pending, daemon=True)
        self._monitor_thread.start()
        
        self.sort_existing()
        
        event_handler = _EventHandler(self)
        observer = Observer()
        observer.schedule(event_handler, str(self.directory), recursive=False)
        observer.start()
        self._observer = observer
        logger.info(f"Started monitoring: {self.directory}")
        self._notify_status("Watching for new files...")

    @property
    def paused(self) -> bool:
        with self._paused_lock:
            return self._paused

    def pause(self) -> None:
        """Pause file sorting (files are still tracked but not moved)."""
        with self._paused_lock:
            self._paused = True
        logger.info("Sorting paused by user")
        self._notify_status("Sorting paused")

    def resume(self) -> None:
        """Resume file sorting."""
        with self._paused_lock:
            self._paused = False
        logger.info("Sorting resumed by user")
        self._notify_status("Sorting resumed")

    def _notify_status(self, message: str) -> None:
        """Notify listeners of status changes."""
        if self.on_status_change:
            try:
                self.on_status_change(message)
            except Exception:
                pass

    def stop(self) -> None:
        """Stop watching and monitoring."""
        if self._observer is not None:
            self._observer.stop()
            self._observer.join()
            self._observer = None
        
        self._stop_event.set()
        if self._monitor_thread is not None:
            self._monitor_thread.join(timeout=2)
            self._monitor_thread = None
        logger.info("Stopped monitoring.")

    def sort_existing(self) -> None:
        """Queue any files/folders that already exist in the directory."""
        file_count = 0
        folder_count = 0
        skipped = 0
        
        for entry in self.directory.iterdir():
            if entry.is_file():
                if self._is_temp_or_download(entry):
                    skipped += 1
                    logger.debug(f"Skipped temp/download file: {entry.name}")
                    continue
                self.handle_file(entry)
                file_count += 1
            elif entry.is_dir() and self.sort_folders:
                if not self._is_category_folder(entry):
                    self.handle_folder(entry)
                    folder_count += 1
        
        if file_count > 0:
            logger.info(f"Queued {file_count} existing files for sorting.")
        if folder_count > 0:
            logger.info(f"Queued {folder_count} existing folders for sorting.")
        if skipped > 0:
            logger.info(f"Skipped {skipped} temp/download files.")

    def _is_category_folder(self, folder_path: Path) -> bool:
        """Check if a folder is one of our category folders (shouldn't be sorted)."""
        categories = set(self.extension_map.keys())
        categories.add('Unknown')
        return folder_path.name in categories

    def _is_temp_or_download(self, file_path: Path) -> bool:
        """Check if a file is likely an in-progress download or temp file."""
        name = file_path.name.lower()
        suffix = file_path.suffix.lower()
        
        if suffix in DOWNLOAD_TEMP_EXTENSIONS:
            return True
        
        for suffix_check in DOWNLOAD_TEMP_EXTENSIONS:
            if name.endswith(suffix_check):
                return True
        
        for pattern in DOWNLOAD_TEMP_PATTERNS:
            if re.match(pattern, name, re.IGNORECASE):
                return True
        
        return False

    def _matches_exclude_pattern(self, file_path: Path) -> bool:
        """Check if file matches any user-defined exclude pattern."""
        name = file_path.name
        for pattern in self.exclude_patterns:
            if fnmatch.fnmatch(name, pattern) or fnmatch.fnmatch(name.lower(), pattern.lower()):
                return True
        return False

    def _calculate_wait_time(self, file_size: int) -> float:
        """Calculate appropriate wait time based on file size."""
        size_mb = file_size / (1024 * 1024)
        if size_mb < 10:
            return float(self.base_wait_seconds)
        elif size_mb < self.SIZE_THRESHOLD_MB:
            scale = size_mb / self.SIZE_THRESHOLD_MB
            extra = (self.MAX_WAIT_SECONDS - self.base_wait_seconds) * scale
            return float(self.base_wait_seconds + extra)
        else:
            return float(self.MAX_WAIT_SECONDS)

    def handle_file(self, file_path: Path) -> None:
        """Add a file to the pending queue for stability checking."""
        if not file_path.is_file():
            return
        
        if file_path.parent != self.directory:
            return

        if self._is_temp_or_download(file_path):
            logger.debug(f"Skipping temp/download file: {file_path.name}")
            if self.on_file_skipped:
                self.on_file_skipped(file_path, "Active download detected")
            return

        if self._matches_exclude_pattern(file_path):
            logger.debug(f"Skipping excluded file: {file_path.name}")
            if self.on_file_skipped:
                self.on_file_skipped(file_path, "Matches exclude pattern")
            return

        try:
            stat = file_path.stat()
            size = stat.st_size
            mtime = stat.st_mtime
            with self._pending_lock:
                self._pending_files[file_path] = (size, mtime, time.time())
        except FileNotFoundError:
            pass

    def handle_folder(self, folder_path: Path) -> None:
        """Add a folder to the pending queue for sorting."""
        if not self.sort_folders:
            return
        
        if not folder_path.is_dir():
            return
        
        if folder_path.parent != self.directory:
            return
        
        if self._is_category_folder(folder_path):
            return
        
        if self._matches_exclude_pattern(folder_path):
            logger.debug(f"Skipping excluded folder: {folder_path.name}")
            if self.on_file_skipped:
                self.on_file_skipped(folder_path, "Matches exclude pattern")
            return
        
        if self._folder_has_active_downloads(folder_path):
            logger.debug(f"Skipping folder with active downloads: {folder_path.name}")
            if self.on_file_skipped:
                self.on_file_skipped(folder_path, "Contains active downloads")
            return
        
        try:
            mtime = self._get_folder_latest_mtime(folder_path)
            with self._pending_lock:
                self._pending_folders[folder_path] = (mtime, time.time())
        except (FileNotFoundError, PermissionError):
            pass

    def _folder_has_active_downloads(self, folder_path: Path) -> bool:
        """Check if folder contains any active download files."""
        try:
            for item in folder_path.rglob('*'):
                if item.is_file() and self._is_temp_or_download(item):
                    return True
        except (PermissionError, OSError):
            pass
        return False

    def _get_folder_latest_mtime(self, folder_path: Path) -> float:
        """Get the most recent modification time of any file in the folder."""
        latest = folder_path.stat().st_mtime
        try:
            for item in folder_path.rglob('*'):
                if item.is_file():
                    mtime = item.stat().st_mtime
                    if mtime > latest:
                        latest = mtime
        except (PermissionError, OSError):
            pass
        return latest

    def _analyze_folder_content(self, folder_path: Path) -> str:
        """Analyze folder contents and determine the dominant category."""
        category_counts: Dict[str, int] = {}
        category_sizes: Dict[str, int] = {}
        
        try:
            for item in folder_path.rglob('*'):
                if item.is_file():
                    ext = item.suffix.lower().lstrip('.')
                    size = item.stat().st_size
                    
                    category = 'Unknown'
                    for cat, extensions in self.extension_map.items():
                        if ext in extensions:
                            category = cat
                            break
                    
                    category_counts[category] = category_counts.get(category, 0) + 1
                    category_sizes[category] = category_sizes.get(category, 0) + size
        except (PermissionError, OSError):
            pass
        
        if not category_sizes:
            return 'Unknown'
        
        primary_categories = {'Videos', 'Audio', 'Images', 'Programs'}
        for cat in primary_categories:
            if cat in category_sizes:
                total_size = sum(category_sizes.values())
                if category_sizes[cat] > total_size * 0.5:
                    return cat
        
        return max(category_sizes, key=category_sizes.get)

    def _monitor_pending(self) -> None:
        """Background loop that checks for file/folder stability."""
        while not self._stop_event.is_set():
            files_ready = []
            folders_ready = []
            
            if self.paused:
                time.sleep(1)
                continue
            
            with self._pending_lock:
                current_time = time.time()
                
                for path, (last_size, last_mtime, tracked_since) in list(self._pending_files.items()):
                    try:
                        if not path.exists():
                            del self._pending_files[path]
                            continue
                        
                        if self._is_temp_or_download(path):
                            del self._pending_files[path]
                            logger.debug(f"Removed from queue (now temp file): {path.name}")
                            continue
                            
                        stat = path.stat()
                        current_size = stat.st_size
                        current_mtime = stat.st_mtime
                        
                        size_stable = current_size == last_size
                        mtime_stable = current_mtime == last_mtime
                        
                        if size_stable and mtime_stable:
                            wait_time = self._calculate_wait_time(current_size)
                            if current_time - tracked_since >= wait_time:
                                files_ready.append(path)
                                del self._pending_files[path]
                        else:
                            self._pending_files[path] = (current_size, current_mtime, current_time)
                    except (FileNotFoundError, PermissionError):
                        del self._pending_files[path]
                
                for path, (last_mtime, tracked_since) in list(self._pending_folders.items()):
                    try:
                        if not path.exists():
                            del self._pending_folders[path]
                            continue
                        
                        if self._folder_has_active_downloads(path):
                            self._pending_folders[path] = (last_mtime, current_time)
                            continue
                        
                        current_mtime = self._get_folder_latest_mtime(path)
                        
                        if current_mtime == last_mtime:
                            if current_time - tracked_since >= self.FOLDER_WAIT_SECONDS:
                                folders_ready.append(path)
                                del self._pending_folders[path]
                        else:
                            self._pending_folders[path] = (current_mtime, current_time)
                    except (FileNotFoundError, PermissionError):
                        del self._pending_folders[path]
            
            for path in files_ready:
                category = self._get_category_for_file(path)
                if self.auto_sort:
                    self._process_move(path, category)
                else:
                    with self._pending_lock:
                        self._ready_files[path] = category
                        self._new_files_since_notify += 1
                    if category == 'Unknown' and self.on_unknown_file:
                        self.on_unknown_file(path, path.suffix)
            
            for path in folders_ready:
                category = self._analyze_folder_content(path)
                if self.auto_sort:
                    self._process_folder_move(path, category)
                else:
                    with self._pending_lock:
                        self._ready_folders[path] = category
                        self._new_files_since_notify += 1
            
            self._check_batch_notification()
            time.sleep(0.5)

    def _get_category_for_file(self, file_path: Path) -> str:
        """Determine the category for a file."""
        ext = file_path.suffix.lower().lstrip('.')
        
        if ext in self.learned_extensions:
            return self.learned_extensions[ext]
        
        for category, extensions in self.extension_map.items():
            if ext in extensions:
                return category
        return 'Unknown'

    def _check_batch_notification(self) -> None:
        """Send batched notification if enough time has passed."""
        current_time = time.time()
        with self._pending_lock:
            if self._new_files_since_notify > 0:
                if current_time - self._last_notify_time >= self._notify_batch_delay:
                    count = self._new_files_since_notify
                    self._new_files_since_notify = 0
                    self._last_notify_time = current_time
                    
                    if self.on_files_ready:
                        self.on_files_ready(count)
                    
                    if not self.auto_sort and self.notifications_enabled and self.on_notification:
                        if count == 1:
                            self.on_notification("File Ready", "1 file ready to sort")
                        else:
                            self.on_notification("Files Ready", f"{count} files ready to sort")

    def get_ready_items(self) -> Tuple[Dict[Path, str], Dict[Path, str]]:
        """Get all files and folders that are ready to sort."""
        with self._pending_lock:
            return dict(self._ready_files), dict(self._ready_folders)

    def get_ready_count(self) -> int:
        """Get count of items ready to sort."""
        with self._pending_lock:
            return len(self._ready_files) + len(self._ready_folders)

    def sort_specific_item(self, path: Path, category: str) -> bool:
        """Sort a specific item to a specific category."""
        with self._pending_lock:
            if path in self._ready_files:
                del self._ready_files[path]
            elif path in self._ready_folders:
                del self._ready_folders[path]
            else:
                return False
        
        if path.is_dir():
            self._process_folder_move(path, category)
        else:
            self._process_move(path, category)
        return True

    def skip_item(self, path: Path) -> bool:
        """Remove an item from the ready queue without sorting."""
        with self._pending_lock:
            if path in self._ready_files:
                del self._ready_files[path]
                return True
            elif path in self._ready_folders:
                del self._ready_folders[path]
                return True
        return False

    def sort_all_ready(self) -> int:
        """Sort all ready items. Returns count of items sorted."""
        with self._pending_lock:
            files = dict(self._ready_files)
            folders = dict(self._ready_folders)
            self._ready_files.clear()
            self._ready_folders.clear()
        
        count = 0
        for path, category in files.items():
            if path.exists():
                self._process_move(path, category)
                count += 1
        
        for path, category in folders.items():
            if path.exists():
                self._process_folder_move(path, category)
                count += 1
        
        return count

    def learn_extension(self, ext: str, category: str) -> None:
        """Teach the sorter where to put a specific extension."""
        ext = ext.lower().lstrip('.')
        self.learned_extensions[ext] = category

    def _get_destination_for_category(self, category: str) -> Path:
        """Get the destination folder for a category."""
        custom_dest = self.destination_folders.get(category)
        if custom_dest:
            return Path(custom_dest)
        return self.directory / category

    def _process_move(self, file_path: Path, target_category: Optional[str] = None) -> None:
        """Perform the actual move operation."""
        if target_category is None:
            target_category = self._get_category_for_file(file_path)
        
        dest_dir = self._get_destination_for_category(target_category)
        dest_dir.mkdir(parents=True, exist_ok=True)
        
        dest_path = dest_dir / file_path.name
        
        if dest_path.exists():
            logger.warning(f"Duplicate Hunter: Filename conflict for '{file_path.name}'. Renaming.")
            base = dest_path.stem
            ext_full = dest_path.suffix
            counter = 1
            while dest_path.exists():
                dest_path = dest_dir / f"{base}_{counter}{ext_full}"
                counter += 1

        try:
            shutil.move(str(file_path), str(dest_path))
            dest_display = str(dest_dir) if dest_dir != self.directory / target_category else f"{target_category}/"
            logger.info(f"Moved: {file_path.name} -> {dest_display}")
            
            if self.on_move_complete:
                try:
                    self.on_move_complete(file_path.name, target_category, False)
                except TypeError:
                    self.on_move_complete()
            
            if self.auto_sort and self.notifications_enabled and self.on_notification:
                self.on_notification("File Sorted", f"{file_path.name} → {dest_display}")
        except Exception as e:
            logger.error(f"Failed to move {file_path.name}: {e}")

    def _process_folder_move(self, folder_path: Path, target_category: Optional[str] = None) -> None:
        """Move the entire folder to appropriate category."""
        if target_category is None:
            target_category = self._analyze_folder_content(folder_path)
        
        dest_dir = self._get_destination_for_category(target_category)
        dest_dir.mkdir(parents=True, exist_ok=True)
        
        dest_path = dest_dir / folder_path.name
        
        if dest_path.exists():
            logger.warning(f"Duplicate folder detected: '{folder_path.name}'. Renaming.")
            base = folder_path.name
            counter = 1
            while dest_path.exists():
                dest_path = dest_dir / f"{base}_{counter}"
                counter += 1

        try:
            shutil.move(str(folder_path), str(dest_path))
            file_count = sum(1 for _ in dest_path.rglob('*') if _.is_file())
            dest_display = str(dest_dir) if dest_dir != self.directory / target_category else f"{target_category}/"
            logger.info(f"Moved folder: {folder_path.name}/ ({file_count} files) -> {dest_display}")
            
            if self.on_move_complete:
                try:
                    self.on_move_complete(f"{folder_path.name}/ ({file_count} files)", target_category, True)
                except TypeError:
                    self.on_move_complete()
            
            if self.auto_sort and self.notifications_enabled and self.on_notification:
                self.on_notification("Folder Sorted", f"{folder_path.name}/ ({file_count} files) → {dest_display}")
        except Exception as e:
            logger.error(f"Failed to move folder {folder_path.name}: {e}")

    @property
    def pending_count(self) -> int:
        with self._pending_lock:
            return len(self._pending_files) + len(self._pending_folders)