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
    'Videos': ['mp4', 'mkv', 'avi', 'mov', 'flv', 'webm', 'wmv', 'm4v'],
    'Images': ['jpg', 'jpeg', 'png', 'gif', 'bmp', 'svg', 'webp', 'ico', 'tiff', 'tif', 'heic', 'heif'],
    'Documents': ['pdf', 'doc', 'docx', 'txt', 'md', 'rtf', 'ppt', 'pptx', 'xls', 'xlsx', 'csv', 'ods', 'odt', 'epub', 'mobi'],
    'Audio': ['mp3', 'wav', 'flac', 'aac', 'm4a', 'ogg', 'wma', 'opus'],
    'Programs': ['exe', 'msi', 'deb', 'rpm', 'sh', 'bat', 'apk', 'iso', 'dmg', 'appimage', 'run'],
    'Archives': ['zip', 'rar', '7z', 'tar', 'gz', 'bz2', 'xz', 'tgz', 'tbz2'],
    'Code': ['py', 'js', 'ts', 'html', 'css', 'json', 'xml', 'yaml', 'yml', 'sql', 'java', 'c', 'cpp', 'h', 'hpp', 'rs', 'go'],
    'Unknown': [],
}

DEFAULT_EXCLUDE_PATTERNS = [
    '*.tmp',
    '*.temp',
    '.DS_Store',
    'Thumbs.db',
    'desktop.ini',
]

def get_default_destination_folders():
    """Get default destination folders based on common system paths."""
    home = os.path.expanduser('~')
    return {
        'Videos': os.path.join(home, 'Videos'),
        'Images': os.path.join(home, 'Pictures'),
        'Documents': os.path.join(home, 'Documents'),
        'Audio': os.path.join(home, 'Music'),
        'Programs': None,  # None = stay in watched folder
        'Archives': None,
        'Code': None,
        'Unknown': None,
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
    
    if 'extension_map' not in config:
        config['extension_map'] = DEFAULT_EXTENSION_MAP
    if 'onboarding_done' not in config:
        config['onboarding_done'] = False
    if 'run_at_startup' not in config:
        config['run_at_startup'] = False
    if 'directory' not in config:
        config['directory'] = None
    if 'stats' not in config:
        config['stats'] = {'total_cleaned': 0, 'folders_cleaned': 0}
    if 'exclude_patterns' not in config:
        config['exclude_patterns'] = DEFAULT_EXCLUDE_PATTERNS.copy()
    if 'wait_seconds' not in config:
        config['wait_seconds'] = 5
    if 'sorting_enabled' not in config:
        config['sorting_enabled'] = True
    if 'sort_folders' not in config:
        config['sort_folders'] = True
    if 'notifications_enabled' not in config:
        config['notifications_enabled'] = True
    if 'auto_sort' not in config:
        config['auto_sort'] = False  # Manual mode by default now
    if 'destination_folders' not in config:
        config['destination_folders'] = get_default_destination_folders()
    if 'learned_extensions' not in config:
        config['learned_extensions'] = {}  # User-taught unknown extensions
    if 'batch_notification_delay' not in config:
        config['batch_notification_delay'] = 5  # Seconds to batch notifications
    if 'api_enabled' not in config:
        config['api_enabled'] = False
    if 'api_host' not in config:
        config['api_host'] = '127.0.0.1'
    if 'api_port' not in config:
        config['api_port'] = 8742
    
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