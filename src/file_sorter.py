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
        if not event.is_directory:
            self._sorter.handle_file(Path(event.src_path))

    def on_moved(self, event: FileMovedEvent) -> None:
        if not event.is_directory:
            self._sorter.handle_file(Path(event.dest_path))


class FileSorter:
    """Watches a directory and moves files into subfolders by type.

    Uses a background thread to check for file stability (non-blocking).
    Includes protection against moving active downloads.
    """

    MIN_WAIT_SECONDS = 5
    MAX_WAIT_SECONDS = 30
    SIZE_THRESHOLD_MB = 100

    def __init__(
        self,
        directory: Path,
        extension_map: Dict[str, List[str]],
        wait_seconds: int = 5,
        exclude_patterns: Optional[List[str]] = None,
    ) -> None:
        self.directory = directory
        self.extension_map = extension_map
        self.base_wait_seconds = max(wait_seconds, self.MIN_WAIT_SECONDS)
        self.exclude_patterns = exclude_patterns or []
        self._observer: Optional[Observer] = None
        
        self._paused = False
        self._paused_lock = threading.Lock()
        
        self._pending_files: Dict[Path, Tuple[int, float, float]] = {}
        self._pending_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._monitor_thread: Optional[threading.Thread] = None
        
        self.on_move_complete: Optional[Callable[[], None]] = None
        self.on_file_skipped: Optional[Callable[[Path, str], None]] = None
        self.on_status_change: Optional[Callable[[str], None]] = None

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
        """Queue any files that already exist in the directory (excluding temp/download files)."""
        count = 0
        skipped = 0
        for entry in self.directory.iterdir():
            if entry.is_file():
                if self._is_temp_or_download(entry):
                    skipped += 1
                    logger.debug(f"Skipped temp/download file: {entry.name}")
                    continue
                self.handle_file(entry)
                count += 1
        if count > 0:
            logger.info(f"Queued {count} existing files for sorting.")
        if skipped > 0:
            logger.info(f"Skipped {skipped} temp/download files.")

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

    def _monitor_pending(self) -> None:
        """Background loop that checks for file stability and moves files."""
        while not self._stop_event.is_set():
            files_to_move = []
            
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
                                files_to_move.append(path)
                                del self._pending_files[path]
                        else:
                            self._pending_files[path] = (current_size, current_mtime, current_time)
                    except (FileNotFoundError, PermissionError):
                        del self._pending_files[path]
            
            for path in files_to_move:
                self._process_move(path)
                
            time.sleep(0.5)

    def _process_move(self, file_path: Path) -> None:
        """Perform the actual move operation."""
        ext = file_path.suffix.lower().lstrip('.')
        target_category = 'Unknown'
        
        for category, extensions in self.extension_map.items():
            if ext in extensions:
                target_category = category
                break
        
        dest_dir = self.directory / target_category
        dest_dir.mkdir(parents=True, exist_ok=True)
        
        dest_path = dest_dir / file_path.name
        
        # Handle naming conflicts
        if dest_path.exists():
            logger.warning(f"Duplicate Hunter: Filename contact detected for '{file_path.name}'. Renaming to avoid overwrite.")
            base = dest_path.stem
            ext_full = dest_path.suffix
            counter = 1
            while dest_path.exists():
                dest_path = dest_dir / f"{base}_{counter}{ext_full}"
                counter += 1

        try:
            shutil.move(str(file_path), str(dest_path))
            logger.info(f"Moved: {file_path.name} -> {target_category}/")
            
            if self.on_move_complete:
                try:
                    self.on_move_complete(file_path.name, target_category)
                except TypeError:
                    self.on_move_complete()
        except Exception as e:
            logger.error(f"Failed to move {file_path.name}: {e}")

    @property
    def pending_count(self) -> int:
        with self._pending_lock:
            return len(self._pending_files)