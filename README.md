# z-sort ⚡

**z-sort** is a lightweight, high-performance file-sorting utility for Windows and Linux. It monitors a directory and automatically organizes incoming files into folders (Videos, Images, Documents, etc.) based on their extensions.

Designed to be unobtrusive and efficient, **z-sort** runs in your system tray and uses a non-blocking stability check to ensure your files are never moved while they are still being written or downloaded.

## Key Features

*   **Non-Blocking Stability Check**: Monitors multiple files simultaneously. Files are only moved after their size remains constant for 3 seconds.
*   **Duplicate Hunter**: Automatically detects and renames files to avoid overwriting existing data.
*   **Janitor's Report**: Tracks exactly how many files have been cleaned up in the "About" section.
*   **Sassy Onboarding**: A brief, humorous introduction for new users.
*   **System Tray Integration**: Stay organized without the clutter. Access settings, logs, and controls directly from the tray.
*   **Advanced Settings Dashboard**: Customize your folder mapping (extension map) with a professional table interface.
*   **Autostart Support**: Toggle "Run at Startup" directly from the settings (Linux).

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
python z_sort.py
```

*   **First Run**: You will be prompted to select a directory to watch and see the "Sassy Janitor" onboarding.
*   **Advanced Settings**: Right-click the tray icon and select **Advanced Settings** to manage extensions.
*   **About**: See the "Janitor's Report" to see how many files you've cleaned up.

## Packaging & Self-Building

For those who want to build the standalone executable themselves (to customize icons or features), please see the [BUILDING.md](BUILDING.md) guide.

To create the Linux binary right now:
```bash
pyinstaller z_sort.spec
```
Your "one-click" executable will appear in the `dist/` folder.

## License

This project is licensed under the **MIT License** - see the [LICENSE](LICENSE) file for details.

---
Built with ❤️ **By Zeno** using Python, Watchdog, and Pystray.
Licensed under the **MIT License**.