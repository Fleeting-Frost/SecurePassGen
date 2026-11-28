"""Persistent progressive lockout tracker for master password authentication."""

from __future__ import annotations

import json
import math
import os
import time

from .paths import atomic_write

STATE_FILE_NAME = "lockout.dat"
DPAPI_PREFIX = "dpapi:"

# Lock-screen cooldown in seconds per consecutive failure count.
# The 5th failure starts locking out; the values are a security policy and must not change.
COOLDOWN_TABLE_SECONDS: dict[int, int] = {5: 10, 6: 10, 7: 30, 8: 45, 9: 60, 10: 300}
# From the 11th failure on, each failure adds BASE + STEP * n minutes on top of the
# cumulative escalation that started at the 10th failure (5 minutes).
COOLDOWN_ESCALATION_BASE_MINUTES = 5
COOLDOWN_ESCALATION_STEP_MINUTES = 2
COOLDOWN_ESCALATION_FIRST_FAIL = 11
SECONDS_PER_MINUTE = 60
SECONDS_PER_HOUR = 3600
# Number of failures after which the "forgot master password" entry point appears.
FORGOT_PASSWORD_THRESHOLD = 3


def _resolve_now(now: float | None) -> float:
    """Return *now*, or the current wall-clock time when it is not supplied."""
    return time.time() if now is None else float(now)


def cooldown_seconds(fails: int) -> int:
    """Compute cooldown duration in seconds for the N-th consecutive failure."""
    if fails < min(COOLDOWN_TABLE_SECONDS):
        return 0
    if fails in COOLDOWN_TABLE_SECONDS:
        return COOLDOWN_TABLE_SECONDS[fails]
    extra_mins = sum(
        COOLDOWN_ESCALATION_BASE_MINUTES + COOLDOWN_ESCALATION_STEP_MINUTES * k
        for k in range(COOLDOWN_ESCALATION_FIRST_FAIL, fails + 1)
    )
    return (COOLDOWN_ESCALATION_BASE_MINUTES + extra_mins) * SECONDS_PER_MINUTE


def format_duration(seconds: int) -> str:
    """Render a cooldown duration as a compact Chinese string (e.g. "1 时 05 分 00 秒")."""
    s = max(0, int(seconds))
    h, rem = divmod(s, SECONDS_PER_HOUR)
    m, sec = divmod(rem, SECONDS_PER_MINUTE)
    if h:
        return f"{h} 时 {m:02d} 分 {sec:02d} 秒"
    if m:
        return f"{m} 分 {sec:02d} 秒"
    return f"{sec} 秒"


class LockoutTracker:
    """Tracks failed unlock attempts and cooldown deadlines across app restarts."""

    FILE = STATE_FILE_NAME

    def __init__(self, data_dir: str):
        self.data_dir = data_dir
        self.path = os.path.join(data_dir, self.FILE)
        self.fails: int = 0
        self._locked_until: float = 0.0
        self._load()

    def _read_state_text(self) -> str:
        """Read the raw persisted state, or "" when missing or unreadable."""
        if not os.path.exists(self.path):
            return ""
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return ""

    @staticmethod
    def _dpapi_unprotect(raw: str) -> str:
        """Decrypt a DPAPI-protected state blob, or "" when unavailable."""
        try:
            from ..platform import win32
            return win32.dpapi_unprotect(raw)
        except Exception:
            return ""

    @staticmethod
    def _dpapi_protect(payload: str) -> str:
        """Encrypt a state blob with DPAPI when possible, else return it unchanged."""
        try:
            from ..platform import win32
            return win32.dpapi_protect(payload) or payload
        except Exception:
            return payload

    def _apply_state(self, raw: str) -> None:
        """Restore fail count and lock deadline from a JSON state blob."""
        try:
            data = json.loads(raw)
            self.fails = max(0, int(data.get("fails", 0)))
            self._locked_until = max(0.0, float(data.get("locked_until", 0.0)))
        except (ValueError, TypeError):
            self.fails = 0
            self._locked_until = 0.0

    def _load(self) -> None:
        raw = self._read_state_text()
        if not raw:
            return
        if raw.startswith(DPAPI_PREFIX):
            raw = self._dpapi_unprotect(raw)
        if not raw:
            return
        self._apply_state(raw)

    def _save(self) -> None:
        os.makedirs(self.data_dir, exist_ok=True)
        payload = json.dumps({"fails": self.fails, "locked_until": self._locked_until}, separators=(",", ":"))
        out = self._dpapi_protect(payload)
        try:
            atomic_write(self.path, out.encode("utf-8"))
        except OSError:
            pass

    @property
    def can_show_forgot(self) -> bool:
        """Whether the recovery entry point should be offered to the user."""
        return self.fails >= FORGOT_PASSWORD_THRESHOLD

    def remaining_seconds(self, now: float | None = None) -> int:
        """Seconds left on the current lock, rounded up, or 0 when unlocked."""
        t = _resolve_now(now)
        if self._locked_until <= t:
            return 0
        return max(0, math.ceil(self._locked_until - t))

    def is_locked(self, now: float | None = None) -> bool:
        """Whether unlock attempts are currently blocked by a cooldown."""
        return self.remaining_seconds(now) > 0

    def record_failure(self, now: float | None = None) -> int:
        """Register a failed unlock attempt and return its cooldown in seconds."""
        t = _resolve_now(now)
        self.fails += 1
        dur = cooldown_seconds(self.fails)
        if dur > 0:
            self._locked_until = max(self._locked_until, t + dur)
        self._save()
        return dur

    def reset(self) -> None:
        """Clear the fail counter and any active cooldown."""
        self.fails = 0
        self._locked_until = 0.0
        self._save()
