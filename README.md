# z-sort ⚡

**z-sort** is a lightweight, high-performance file-sorting utility for Windows and Linux. It monitors a directory and automatically organizes incoming files into folders (Videos, Images, Documents, etc.) based on their extensions.

Designed to be unobtrusive and efficient, **z-sort** runs in your system tray with **download protection** to ensure your files are never moved while they are still being downloaded.

## Key Features

### 🛡️ Download Protection (v2.0)
*   **Smart Download Detection**: Automatically detects and skips active downloads (`.crdownload`, `.part`, `.download`, torrent files, etc.)
*   **Modification Time Tracking**: Monitors both file size AND modification time for more accurate stability detection
*   **Progressive Wait Times**: Larger files get longer wait times (5-30 seconds) to ensure they're truly complete
*   **Exclude Patterns**: Define custom patterns (e.g., `*.log`, `backup_*`) for files that should never be sorted

### 📁 Smart Folder Sorting (v2.1)
*   **Keep Files Together**: Folders (like torrent downloads) are moved as a whole unit - files inside stay together
*   **Content Analysis**: Folders are categorized based on their dominant file type (e.g., a folder with .mkv + .srt files → Videos)
*   **Nested File Protection**: Files inside subfolders are NEVER touched individually - only the parent folder moves
*   **Active Download Detection**: Folders containing any active downloads are skipped until complete

### 🎯 Manual Sort Mode (v2.2 - NEW)
*   **Review Before Sorting**: Files are detected and queued, but YOU decide when to sort
*   **Sort Now Button**: Click to review all pending files and approve/change destinations
*   **Per-File Control**: Change destination for any file, skip files, or sort all at once
*   **Unknown File Prompts**: "I don't recognize .xyz - where should it go?" with "Remember this" option
*   **Batched Notifications**: "8 files ready to sort" instead of spamming per-file

### 📍 Custom Destinations (v2.2 - NEW)
*   **System Folder Integration**: Sort directly to ~/Pictures, ~/Videos, ~/Documents, ~/Music
*   **Per-Category Paths**: Set different destination for each file type
*   **Keep Downloads Clean**: Unknown files stay in Downloads, everything else goes to proper folders

### ⏸️ User Control
*   **Pause/Resume**: Temporarily pause sorting from the main window or system tray
*   **Auto-Sort Toggle**: Switch between automatic and manual sorting modes
*   **Activity Log**: See real-time activity of what's being sorted or skipped
*   **Desktop Notifications**: Get notified when files/folders are sorted (toggleable)
*   **Configurable Wait Time**: Adjust the stability wait time (3-60 seconds) in settings

### 🌐 REST API for AI Agents (v2.3 - NEW)
*   **Full REST API**: Control z-sort programmatically from any application
*   **Real-time Events**: Server-Sent Events (SSE) for live updates
*   **OpenAPI Documentation**: Auto-generated docs at `/docs`
*   **AI Agent Integration**: Perfect for MCP servers, automation tools, and AI ecosystems

### Core Features
*   **Non-Blocking Stability Check**: Files are only moved after their size and modification time remain constant
*   **Duplicate Hunter**: Automatically detects and renames files to avoid overwriting existing data
*   **Janitor's Report**: Tracks exactly how many files have been cleaned up
*   **System Tray Integration**: Access settings, pause/resume, and controls directly from the tray
*   **Advanced Settings Dashboard**: Customize folder mappings with a tabbed settings interface
*   **Autostart Support**: Toggle "Run at Startup" directly from settings (Linux)

## Installation

1.  **Clone or download** the repository.
2.  **Create a virtual environment**:
    ```bash
    python3 -m venv venv
    source venv/bin/activate  # Windows: venv\Scripts\activate
    ```
3.  **Install dependencies**:
    ```bash
    pip install -r requirements.txt
    ```

## Usage

Launch the application:
```bash
cd src
python z_sort.py
```

*   **First Run**: You will be prompted to select a directory to watch and see the onboarding.
*   **Pause Sorting**: Check the "Pause" checkbox or use the tray menu to temporarily stop sorting.
*   **Settings**: Click "Settings" to manage extensions, exclude patterns, and download protection options.
*   **Activity Log**: The main window shows real-time activity of sorted and skipped files.

## Download Protection Details

z-sort automatically skips files with these extensions:
- Browser downloads: `.crdownload`, `.part`, `.partial`, `.download`, `.opdownload`
- Torrent clients: `.!ut`, `.bc!`, `.aria2`, `.td`
- General temp files: `.tmp`, `.temp`, `.incomplete`

You can also add custom exclude patterns in Settings → Download Protection.

## REST API for AI Agents

Enable the API in Settings → General → API Server to integrate z-sort with AI agents and automation tools.

### Quick Start
```bash
# Enable API in settings, then access:
curl http://127.0.0.1:8742/api/status
```

### API Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/status` | GET | Get current sorter status |
| `/api/ready` | GET | Get files ready to sort |
| `/api/pending` | GET | Get files being checked |
| `/api/sort/all` | POST | Sort all ready files |
| `/api/sort/item?path=...` | POST | Sort specific file |
| `/api/sort/skip?path=...` | POST | Skip a file |
| `/api/pause` | POST | Pause sorting |
| `/api/resume` | POST | Resume sorting |
| `/api/history` | GET | Get move history |
| `/api/events` | GET | SSE stream for real-time events |
| `/api/config/destinations` | GET/PUT | Manage destination folders |
| `/api/config/learn` | POST | Teach new file extensions |

### Real-time Events (SSE)
```javascript
const events = new EventSource('http://127.0.0.1:8742/api/events');
events.addEventListener('files_ready', (e) => {
  console.log('Files ready:', JSON.parse(e.data));
});
events.addEventListener('move_complete', (e) => {
  console.log('File moved:', JSON.parse(e.data));
});
```

### OpenAPI Documentation
Interactive API docs available at `http://127.0.0.1:8742/docs`

## Packaging & Self-Building

For those who want to build the standalone executable themselves, please see the [BUILDING.md](docs/BUILDING.md) guide.

To create the Linux binary:
```bash
pyinstaller z_sort.spec
```
Your executable will appear in the `dist/` folder.

## License

This project is licensed under the **MIT License** - see the [LICENSE](LICENSE) file for details.

---
Built with ❤️ **By Zeno** using Python, Watchdog, and Pystray.
Licensed under the **MIT License**.