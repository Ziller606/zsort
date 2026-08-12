"""REST API server for z-sort.

Provides endpoints for AI agents and external applications to:
- Monitor file sorting status and progress
- Trigger sorting operations
- Read move history and records
- Configure settings
- Receive real-time events via Server-Sent Events (SSE)

Run standalone: python api_server.py
Or import and run alongside the GUI.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from dataclasses import dataclass, asdict
from collections import deque

from fastapi import FastAPI, HTTPException, BackgroundTasks, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
import uvicorn

logger = logging.getLogger(__name__)

app = FastAPI(
    title="z-sort API",
    description="API for intelligent file sorting. Integrate with AI agents and automation tools.",
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@dataclass
class MoveRecord:
    """Record of a file/folder move operation."""
    timestamp: str
    source: str
    destination: str
    category: str
    is_folder: bool
    file_count: int = 1
    success: bool = True
    error: Optional[str] = None


@dataclass
class Event:
    """Real-time event for SSE streaming."""
    type: str
    timestamp: str
    data: Dict[str, Any]


class SortRequest(BaseModel):
    """Request to sort specific files."""
    paths: List[str] = Field(..., description="List of file paths to sort")
    category: Optional[str] = Field(None, description="Target category (auto-detect if not specified)")


class DestinationUpdate(BaseModel):
    """Update destination folder for a category."""
    category: str
    path: Optional[str] = Field(None, description="Destination path, null to use default")


class LearnExtensionRequest(BaseModel):
    """Teach the sorter about a new extension."""
    extension: str = Field(..., description="File extension without dot (e.g., 'xyz')")
    category: str = Field(..., description="Category to assign")


class APIState:
    """Shared state between API and file sorter."""
    
    def __init__(self):
        self.sorter = None
        self.config = None
        self.move_history: deque[MoveRecord] = deque(maxlen=1000)
        self.events: deque[Event] = deque(maxlen=100)
        self._event_subscribers: List[asyncio.Queue] = []
        self._lock = threading.Lock()
    
    def add_move_record(self, source: str, destination: str, category: str, 
                        is_folder: bool = False, file_count: int = 1,
                        success: bool = True, error: Optional[str] = None):
        """Record a move operation."""
        record = MoveRecord(
            timestamp=datetime.now().isoformat(),
            source=source,
            destination=destination,
            category=category,
            is_folder=is_folder,
            file_count=file_count,
            success=success,
            error=error,
        )
        with self._lock:
            self.move_history.append(record)
        self._emit_event("move_complete", asdict(record))
    
    def _emit_event(self, event_type: str, data: Dict[str, Any]):
        """Emit an event to all subscribers."""
        event = Event(
            type=event_type,
            timestamp=datetime.now().isoformat(),
            data=data,
        )
        with self._lock:
            self.events.append(event)
            for queue in self._event_subscribers:
                try:
                    queue.put_nowait(event)
                except asyncio.QueueFull:
                    pass
    
    def subscribe(self) -> asyncio.Queue:
        """Subscribe to real-time events."""
        queue = asyncio.Queue(maxsize=50)
        with self._lock:
            self._event_subscribers.append(queue)
        return queue
    
    def unsubscribe(self, queue: asyncio.Queue):
        """Unsubscribe from events."""
        with self._lock:
            if queue in self._event_subscribers:
                self._event_subscribers.remove(queue)
    
    def emit_files_ready(self, count: int):
        """Emit event when files are ready to sort."""
        self._emit_event("files_ready", {"count": count})
    
    def emit_status_change(self, status: str):
        """Emit status change event."""
        self._emit_event("status_change", {"status": status})
    
    def emit_progress(self, current: int, total: int, current_file: str):
        """Emit progress event during batch operations."""
        self._emit_event("progress", {
            "current": current,
            "total": total,
            "current_file": current_file,
            "percent": round(current / total * 100, 1) if total > 0 else 0,
        })


state = APIState()


def get_sorter():
    """Get the file sorter instance."""
    if state.sorter is None:
        raise HTTPException(status_code=503, detail="File sorter not initialized")
    return state.sorter


def get_config():
    """Get the config instance."""
    if state.config is None:
        raise HTTPException(status_code=503, detail="Config not loaded")
    return state.config


# === Status Endpoints ===

@app.get("/api/status", tags=["Status"])
async def get_status():
    """Get current sorter status."""
    sorter = get_sorter()
    config = get_config()
    
    return {
        "status": "running",
        "paused": sorter.paused,
        "auto_sort": sorter.auto_sort,
        "watching": str(sorter.directory),
        "pending_count": sorter.pending_count,
        "ready_count": sorter.get_ready_count(),
        "notifications_enabled": sorter.notifications_enabled,
        "sort_folders": sorter.sort_folders,
        "stats": config.get("stats", {}),
    }


@app.get("/api/ready", tags=["Files"])
async def get_ready_files():
    """Get files that are ready to be sorted."""
    sorter = get_sorter()
    files, folders = sorter.get_ready_items()
    
    result = []
    for path, category in files.items():
        dest = sorter._get_destination_for_category(category)
        result.append({
            "path": str(path),
            "name": path.name,
            "type": "file",
            "extension": path.suffix,
            "category": category,
            "destination": str(dest),
            "is_unknown": category == "Unknown",
        })
    
    for path, category in folders.items():
        dest = sorter._get_destination_for_category(category)
        file_count = sum(1 for _ in path.rglob('*') if _.is_file())
        result.append({
            "path": str(path),
            "name": path.name,
            "type": "folder",
            "category": category,
            "destination": str(dest),
            "file_count": file_count,
        })
    
    return {"count": len(result), "items": result}


@app.get("/api/pending", tags=["Files"])
async def get_pending_files():
    """Get files that are still being checked for stability."""
    sorter = get_sorter()
    
    with sorter._pending_lock:
        files = list(sorter._pending_files.keys())
        folders = list(sorter._pending_folders.keys())
    
    return {
        "files": [{"path": str(p), "name": p.name} for p in files],
        "folders": [{"path": str(p), "name": p.name} for p in folders],
        "total": len(files) + len(folders),
    }


# === Sorting Endpoints ===

@app.post("/api/sort/all", tags=["Sorting"])
async def sort_all_ready():
    """Sort all files that are ready."""
    sorter = get_sorter()
    
    files, folders = sorter.get_ready_items()
    total = len(files) + len(folders)
    
    if total == 0:
        return {"sorted": 0, "message": "No files ready to sort"}
    
    count = sorter.sort_all_ready()
    
    return {
        "sorted": count,
        "message": f"Sorted {count} items",
    }


@app.post("/api/sort/item", tags=["Sorting"])
async def sort_specific_item(path: str, category: Optional[str] = None):
    """Sort a specific file or folder."""
    sorter = get_sorter()
    file_path = Path(path)
    
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="File not found")
    
    if category is None:
        if file_path.is_dir():
            category = sorter._analyze_folder_content(file_path)
        else:
            category = sorter._get_category_for_file(file_path)
    
    success = sorter.sort_specific_item(file_path, category)
    
    if not success:
        raise HTTPException(status_code=400, detail="File not in ready queue")
    
    return {
        "success": True,
        "path": str(file_path),
        "category": category,
        "destination": str(sorter._get_destination_for_category(category)),
    }


@app.post("/api/sort/skip", tags=["Sorting"])
async def skip_item(path: str):
    """Skip a file (remove from ready queue without sorting)."""
    sorter = get_sorter()
    file_path = Path(path)
    
    success = sorter.skip_item(file_path)
    
    return {"success": success, "path": str(file_path)}


@app.post("/api/sort/batch", tags=["Sorting"])
async def sort_batch(request: SortRequest):
    """Sort multiple specific files."""
    sorter = get_sorter()
    results = []
    
    for i, path_str in enumerate(request.paths):
        path = Path(path_str)
        state.emit_progress(i + 1, len(request.paths), path.name)
        
        if not path.exists():
            results.append({"path": path_str, "success": False, "error": "Not found"})
            continue
        
        category = request.category
        if category is None:
            if path.is_dir():
                category = sorter._analyze_folder_content(path)
            else:
                category = sorter._get_category_for_file(path)
        
        success = sorter.sort_specific_item(path, category)
        results.append({
            "path": path_str,
            "success": success,
            "category": category,
            "error": None if success else "Not in ready queue",
        })
    
    return {
        "total": len(request.paths),
        "successful": sum(1 for r in results if r["success"]),
        "results": results,
    }


# === Control Endpoints ===

@app.post("/api/pause", tags=["Control"])
async def pause_sorting():
    """Pause file sorting."""
    sorter = get_sorter()
    sorter.pause()
    state.emit_status_change("paused")
    return {"paused": True}


@app.post("/api/resume", tags=["Control"])
async def resume_sorting():
    """Resume file sorting."""
    sorter = get_sorter()
    sorter.resume()
    state.emit_status_change("resumed")
    return {"paused": False}


@app.post("/api/auto-sort", tags=["Control"])
async def set_auto_sort(enabled: bool):
    """Enable or disable automatic sorting."""
    sorter = get_sorter()
    config = get_config()
    
    sorter.auto_sort = enabled
    config["auto_sort"] = enabled
    
    from config import save_config
    save_config(config)
    
    return {"auto_sort": enabled}


# === Configuration Endpoints ===

@app.get("/api/config/destinations", tags=["Configuration"])
async def get_destinations():
    """Get destination folder configuration."""
    sorter = get_sorter()
    config = get_config()
    
    categories = list(config.get("extension_map", {}).keys())
    destinations = config.get("destination_folders", {})
    
    result = {}
    for cat in categories:
        custom = destinations.get(cat)
        default = sorter.directory / cat
        result[cat] = {
            "custom": custom,
            "effective": custom if custom else str(default),
            "is_custom": custom is not None,
        }
    
    return result


@app.put("/api/config/destinations", tags=["Configuration"])
async def update_destination(update: DestinationUpdate):
    """Update destination folder for a category."""
    sorter = get_sorter()
    config = get_config()
    
    if "destination_folders" not in config:
        config["destination_folders"] = {}
    
    config["destination_folders"][update.category] = update.path
    sorter.destination_folders[update.category] = update.path
    
    from config import save_config
    save_config(config)
    
    return {"category": update.category, "path": update.path}


@app.get("/api/config/extensions", tags=["Configuration"])
async def get_extension_map():
    """Get the extension to category mapping."""
    config = get_config()
    return config.get("extension_map", {})


@app.post("/api/config/learn", tags=["Configuration"])
async def learn_extension(request: LearnExtensionRequest):
    """Teach the sorter about a new file extension."""
    sorter = get_sorter()
    config = get_config()
    
    ext = request.extension.lower().lstrip(".")
    sorter.learn_extension(ext, request.category)
    
    if "learned_extensions" not in config:
        config["learned_extensions"] = {}
    config["learned_extensions"][ext] = request.category
    
    from config import save_config
    save_config(config)
    
    return {"extension": ext, "category": request.category}


# === History Endpoints ===

@app.get("/api/history", tags=["History"])
async def get_move_history(
    limit: int = Query(50, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    category: Optional[str] = None,
):
    """Get history of move operations."""
    with state._lock:
        history = list(state.move_history)
    
    if category:
        history = [r for r in history if r.category == category]
    
    history = history[::-1]
    total = len(history)
    history = history[offset:offset + limit]
    
    return {
        "total": total,
        "offset": offset,
        "limit": limit,
        "records": [asdict(r) for r in history],
    }


@app.get("/api/history/stats", tags=["History"])
async def get_history_stats():
    """Get statistics from move history."""
    with state._lock:
        history = list(state.move_history)
    
    if not history:
        return {"total": 0, "by_category": {}, "success_rate": 100}
    
    by_category = {}
    success_count = 0
    
    for record in history:
        if record.category not in by_category:
            by_category[record.category] = {"count": 0, "files": 0}
        by_category[record.category]["count"] += 1
        by_category[record.category]["files"] += record.file_count
        if record.success:
            success_count += 1
    
    return {
        "total": len(history),
        "by_category": by_category,
        "success_rate": round(success_count / len(history) * 100, 1),
    }


# === Real-time Events (SSE) ===

@app.get("/api/events", tags=["Events"])
async def event_stream():
    """Server-Sent Events stream for real-time updates.
    
    Events:
    - files_ready: New files ready to sort
    - move_complete: File/folder was moved
    - status_change: Paused/resumed/etc
    - progress: Progress during batch operations
    """
    async def generate():
        queue = state.subscribe()
        try:
            yield f"event: connected\ndata: {json.dumps({'message': 'Connected to z-sort events'})}\n\n"
            
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=30)
                    yield f"event: {event.type}\ndata: {json.dumps({'timestamp': event.timestamp, **event.data})}\n\n"
                except asyncio.TimeoutError:
                    yield f"event: ping\ndata: {json.dumps({'timestamp': datetime.now().isoformat()})}\n\n"
        finally:
            state.unsubscribe(queue)
    
    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
        },
    )


# === Health Check ===

@app.get("/api/health", tags=["Health"])
async def health_check():
    """Health check endpoint."""
    return {
        "status": "healthy",
        "timestamp": datetime.now().isoformat(),
        "sorter_initialized": state.sorter is not None,
    }


# === Integration with FileSorter ===

def setup_api_callbacks(sorter, config):
    """Set up API state and callbacks."""
    state.sorter = sorter
    state.config = config
    
    original_on_move = sorter.on_move_complete
    
    def on_move_wrapper(filename: str = "", category: str = "", is_folder: bool = False):
        if original_on_move:
            try:
                original_on_move(filename, category, is_folder)
            except TypeError:
                original_on_move()
        
        dest = sorter._get_destination_for_category(category)
        state.add_move_record(
            source=filename,
            destination=str(dest),
            category=category,
            is_folder=is_folder,
        )
    
    sorter.on_move_complete = on_move_wrapper
    
    original_files_ready = sorter.on_files_ready
    
    def on_files_ready_wrapper(count: int):
        if original_files_ready:
            original_files_ready(count)
        state.emit_files_ready(count)
    
    sorter.on_files_ready = on_files_ready_wrapper
    
    logger.info("API callbacks configured")


def run_api_server(host: str = "127.0.0.1", port: int = 8742):
    """Run the API server (blocking)."""
    uvicorn.run(app, host=host, port=port, log_level="info")


def start_api_server_thread(host: str = "127.0.0.1", port: int = 8742) -> threading.Thread:
    """Start the API server in a background thread."""
    thread = threading.Thread(
        target=run_api_server,
        args=(host, port),
        daemon=True,
        name="z-sort-api",
    )
    thread.start()
    logger.info(f"API server started at http://{host}:{port}")
    return thread


if __name__ == "__main__":
    print("z-sort API Server")
    print("Note: Run this alongside the main z-sort application,")
    print("or import and use setup_api_callbacks() to integrate.")
    print("\nStarting standalone server on http://127.0.0.1:8742")
    print("API docs available at http://127.0.0.1:8742/docs")
    run_api_server()
