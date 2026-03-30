"""Simple configuration storage for the file sorter.

The configuration is stored as a JSON file in the user's home directory
(`~/.filesorter_config.json`).  Only the path to the monitored directory
is currently stored, but the structure allows easy extension.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict

# Location of the configuration file.  This file is created when the
# application runs for the first time and is deleted if the user
# chooses to clear their settings.
OLD_CONFIG_PATH = os.path.expanduser('~/.filesorter_config.json')
CONFIG_PATH = os.path.expanduser('~/.zsort_config.json')

# Migrate old config if it exists
if os.path.exists(OLD_CONFIG_PATH) and not os.path.exists(CONFIG_PATH):
    try:
        os.rename(OLD_CONFIG_PATH, CONFIG_PATH)
    except OSError:
        pass

# Default extension mapping.  Modify as needed to support
# additional categories or file types.  Keys are folder names and
# values are lists of extensions (lowercase, without dots).
DEFAULT_EXTENSION_MAP = {
    'Videos': ['mp4', 'mkv', 'avi', 'mov', 'flv'],
    'Images': ['jpg', 'jpeg', 'png', 'gif', 'bmp', 'svg'],
    'Documents': ['pdf', 'doc', 'docx', 'txt', 'md', 'rtf', 'ppt', 'pptx', 'xls', 'xlsx', 'csv', 'ods', 'odt'],
    'Audio': ['mp3', 'wav', 'flac', 'aac', 'm4a', 'ogg'],
    'Programs': ['exe', 'msi', 'deb', 'rpm', 'sh', 'bat', 'apk', 'iso'],
    'Archives': ['zip', 'rar', '7z', 'tar', 'gz', 'bz2', 'xz'],
    'Unknown': [],
}

def save_config(config: Dict[str, Any]) -> None:
    """Save the configuration dictionary to the config file."""
    with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
        json.dump(config, f, indent=4)

def load_config() -> Dict[str, Any]:
    """Load the configuration from disk.  If the file does not exist,
    return a dictionary with default settings.
    """
    config = {}
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
                config = json.load(f)
        except (json.JSONDecodeError, IOError):
            pass
    
    # Ensure all required keys exist in the config
    if 'extension_map' not in config:
        config['extension_map'] = DEFAULT_EXTENSION_MAP
    if 'onboarding_done' not in config:
        config['onboarding_done'] = False
    if 'run_at_startup' not in config:
        config['run_at_startup'] = False
    if 'directory' not in config:
        config['directory'] = None
    if 'stats' not in config:
        config['stats'] = {'total_cleaned': 0}
    
    return config

def clear_config() -> None:
    """Remove the configuration file.  This is called when the user
    opts to change directories so that the wizard runs again on next
    launch.
    """
    try:
        os.remove(CONFIG_PATH)
    except FileNotFoundError:
        pass