"""Persistent (non-secret) application settings."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields

from .paths import atomic_write

# Stored appearance profiles below this value are migrated on load.
_MIN_MODERN_PROFILE = 3
# Legacy (dim, blur) / opacity combinations replaced by the current profile.
_LEGACY_DIM_BLUR = ((20, 0), (58, 2))
_LEGACY_CARD_OPACITY = (74, 85)
# Current appearance defaults (bg_dim, bg_blur, card_opacity).
_MODERN_APPEARANCE = (12, 3, 85)


def _persisted_names(cls: type[Settings]) -> frozenset[str]:
    """Return the names of the dataclass fields that get persisted."""
    return frozenset(f.name for f in fields(cls) if not f.name.startswith("_"))


def _coerced(current: object, value: object) -> object | None:
    """Return *value* when it matches the field type, an int when a float was
    stored for an int field, or None when the value must be ignored."""
    if type(value) is type(current):
        return value
    if type(current) is int and type(value) is float:
        return int(value)
    return None


def _migrate_appearance(s: Settings, data: dict) -> None:
    """Upgrade appearance settings written by pre-3.x releases."""
    if data.get("appearance_profile", 0) < _MIN_MODERN_PROFILE:
        if (s.bg_dim, s.bg_blur) in _LEGACY_DIM_BLUR and s.card_opacity in _LEGACY_CARD_OPACITY:
            s.bg_dim, s.bg_blur, s.card_opacity = _MODERN_APPEARANCE
        s.appearance_profile = _MIN_MODERN_PROFILE


@dataclass
class Settings:
    theme: str = "dark"                  # dark | light | system
    hotkey: str = "Alt+S"
    hotkey_enabled: bool = True
    auto_lock_minutes: int = 10          # 0 = never
    clipboard_clear_seconds: int = 30    # 0 = never
    lock_on_hide: bool = True
    close_to_tray: bool = True
    start_minimized: bool = False
    tray_notified: bool = False
    last_page: str = "generator"
    window_geometry: str = ""

    gen_mode: str = "random"
    gen_length: int = 16
    gen_upper: bool = True
    gen_lower: bool = True
    gen_digits: bool = True
    gen_symbols: bool = True
    gen_exclude_ambiguous: bool = False
    gen_custom: str = ""
    gen_exclude: str = ""
    phrase_words: int = 4
    phrase_separator: str = "-"
    phrase_capitalize: bool = True
    phrase_number: bool = True
    pin_length: int = 6

    bg_enabled: bool = True
    bg_path: str = ""
    bg_dim: int = 12
    bg_blur: int = 3
    card_opacity: int = 85
    appearance_profile: int = 3

    webdav_url: str = ""
    webdav_username: str = ""
    webdav_password_enc: str = ""
    webdav_remote_dir: str = "SecurePassGen"
    webdav_verify_ssl: bool = True
    webdav_last_sync: str = ""
    sync_notice_mute_until: int = 0

    # Production default is False (guarded by 5s warning + master password verification).
    # Temporarily True for local crash-source debugging; flip back to False before release.
    debug_mode: bool = True

    _path: str = ""

    @classmethod
    def load(cls, path: str) -> Settings:
        """Load settings from *path*, falling back to defaults when unreadable."""
        s = cls()
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                names = _persisted_names(cls)
                for k, v in data.items():
                    if k not in names:
                        continue
                    value = _coerced(getattr(s, k), v)
                    if value is not None:
                        setattr(s, k, value)
                _migrate_appearance(s, data)
            except (OSError, ValueError):
                pass
        s._path = path
        return s

    def save(self) -> None:
        """Persist the settings atomically (no-op before a path is assigned)."""
        if not self._path:
            return
        data = {k: v for k, v in asdict(self).items() if not k.startswith("_")}
        try:
            atomic_write(self._path, json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"))
        except OSError:
            pass
