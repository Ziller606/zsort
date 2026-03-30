"""Core logic for the Python file sorter.

This module defines the `FileSorter` class, which watches a single directory
for new files and moves them into subdirectories based on their file
extensions.  It uses the `watchdog` library to monitor the filesystem.
"""

from __future__ import annotations

import os
import shutil
import threading
import time
import logging
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from watchdog.events import FileSystemEventHandler, FileCreatedEvent, FileMovedEvent
from watchdog.observers import Observer

logger = logging.getLogger(__name__)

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
    """

    def __init__(self, directory: Path, extension_map: Dict[str, List[str]], wait_seconds: int = 3) -> None:
        self.directory = directory
        self.extension_map = extension_map
        self.wait_seconds = wait_seconds
        self._observer: Optional[Observer] = None
        
        # Threading for stability monitoring
        self._pending_files: Dict[Path, Tuple[int, float]] = {}
        self._pending_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._monitor_thread: Optional[threading.Thread] = None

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
        """Queue any files that already exist in the directory."""
        count = 0
        for entry in self.directory.iterdir():
            if entry.is_file():
                self.handle_file(entry)
                count += 1
        if count > 0:
            logger.info(f"Queued {count} existing files for sorting.")

    def handle_file(self, file_path: Path) -> None:
        """Add a file to the pending queue for stability checking."""
        if not file_path.is_file():
            return
        
        # Skip files that are already in a category folder (safety check)
        if file_path.parent != self.directory:
            return

        try:
            size = file_path.stat().st_size
            with self._pending_lock:
                self._pending_files[file_path] = (size, time.time())
        except FileNotFoundError:
            pass

    def _monitor_pending(self) -> None:
        """Background loop that checks for file stability and moves files."""
        while not self._stop_event.is_set():
            files_to_move = []
            
            with self._pending_lock:
                current_time = time.time()
                for path, (last_size, last_time) in list(self._pending_files.items()):
                    try:
                        if not path.exists():
                            del self._pending_files[path]
                            continue
                            
                        current_size = path.stat().st_size
                        if current_size == last_size:
                            if current_time - last_time >= self.wait_seconds:
                                files_to_move.append(path)
                                del self._pending_files[path]
                        else:
                            # Size changed, reset timer
                            self._pending_files[path] = (current_size, current_time)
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
            
            # Increment stats if we have a callback
            if hasattr(self, 'on_move_complete') and self.on_move_complete:
                self.on_move_complete()
        except Exception as e:
            logger.error(f"Failed to move {file_path.name}: {e}")

    @property
    def pending_count(self) -> int:
        with self._pending_lock:
            return len(self._pending_files)