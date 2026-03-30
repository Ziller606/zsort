# Building z-sort 🛠️

If you want to build the standalone **z-sort** executable yourself from the source code, follow these instructions for your operating system.

## Prerequisites

- **Python 3.8+** installed.
- Access to a terminal/command prompt.

---

## 🏗️ Building on Linux (Ubuntu, Arch, etc.)

1.  **Clone the repository** and navigate to the folder.
2.  **Set up the environment**:
    ```bash
    python3 -m venv venv
    source venv/bin/activate
    pip install -r requirements.txt
    pip install pyinstaller
    ```
3.  **Generate icons** (optional):
    ```bash
    python assets/icon_generator.py
    ```
4.  **Run the build**:
    ```bash
    pyinstaller z_sort.spec
    ```
5.  **Find your binary**: The "one-click" executable will be in the `dist/` folder named `z-sort`.

---

## 🪟 Building on Windows

1.  **Open PowerShell or Command Prompt** in the project folder.
2.  **Set up the environment**:
    ```powershell
    python -m venv venv
    .\venv\Scripts\activate
    pip install -r requirements.txt
    pip install pyinstaller
    ```
3.  **Generate icons**:
    ```powershell
    python assets/icon_generator.py
    ```
4.  **Run the build**:
    ```powershell
    pyinstaller --onefile --noconsole --icon=assets/z_sort.ico z_sort.py
    ```
5.  **Find your executable**: Your `z_sort.exe` will be in the `dist\` folder.

---

## 📦 What's inside the package?

The build process uses **PyInstaller** to bundle:
- The Python interpreter.
- All dependencies (`watchdog`, `pystray`, `Pillow`, `plyer`).
- The high-res **z-sort** icons.

The result is a single file that does not require Python to be installed on the target machine.

---
Built with ❤️ **By Zeno**.
Licensed under the MIT License.
