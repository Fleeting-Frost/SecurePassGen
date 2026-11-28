"""Filesystem locations for resources and user data."""

from __future__ import annotations

import os
import sys
import time

from .. import APP_NAME

FROZEN = bool(getattr(sys, "frozen", False))
# Project root (source run) or PyInstaller extraction dir (frozen run)
_RES_ROOT = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
REPLACE_RETRIES = 5       # os.replace retries while a lock (Windows) keeps the target busy
REPLACE_RETRY_DELAY = 0.05


def resource_path(*parts: str) -> str:
    """Resolve a bundled resource path, honoring frozen (PyInstaller) layout."""
    return os.path.join(_RES_ROOT, *parts)


def icon_path() -> str:
    """Return the application icon (.ico) path."""
    return resource_path("assets", "icon.ico")


def default_bg_path() -> str:
    """Return the default background image path."""
    return resource_path("assets", "default_bg.jpg")


def data_dir() -> str:
    """Return (creating if needed) the per-user application data directory."""
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    path = os.path.join(base, APP_NAME)
    os.makedirs(path, exist_ok=True)
    return path


def settings_file() -> str:
    """Return the settings JSON path inside the data directory."""
    return os.path.join(data_dir(), "settings.json")


def debug_log_file() -> str:
    """Return the debug log path inside the data directory."""
    return os.path.join(data_dir(), "debug.log")


def ssh_dir() -> str:
    """Return the user's ~/.ssh directory."""
    return os.path.join(os.path.expanduser("~"), ".ssh")


def main_script() -> str:
    """Return the main.py entry-point path used for elevation restarts."""
    return resource_path("main.py")


def _replace_with_retry(tmp: str, path: str) -> None:
    """os.replace with bounded retries for transient PermissionError (Windows file locks)."""
    for attempt in range(REPLACE_RETRIES):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == REPLACE_RETRIES - 1:
                raise
            time.sleep(REPLACE_RETRY_DELAY)


def atomic_write(path: str, data: bytes) -> None:
    """Write file atomically (temp file + fsync + replace)."""
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    _replace_with_retry(tmp, path)
