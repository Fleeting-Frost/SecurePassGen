"""Probabilistic bullet-count obfuscation for lock-screen password entry."""

from __future__ import annotations

import secrets
from collections.abc import Callable

ALWAYS_SHOWN_LEN = 5   # first characters are always displayed
SHOW_DENOMINATOR = 100  # secrets.randbelow(SHOW_DENOMINATOR) < SHOW_PERCENT
SHOW_PERCENT = 55       # percent chance a character beyond the threshold is shown


class ObfuscatedBuffer:
    """Tracks real typed password characters while masking visual length above 5 chars."""

    def __init__(self) -> None:
        self._chars: list[str] = []
        self._shown: list[bool] = []

    def append(self, ch: str, roll_fn: Callable[[], object] | None = None) -> int:
        """Append one character and return the resulting bullet count."""
        if not ch:
            return self.bullet_count
        self._chars.append(ch)
        self._shown.append(self._should_show(roll_fn))
        return self.bullet_count

    def extend(self, text: str, roll_fn: Callable[[], object] | None = None) -> int:
        """Append every character of text (newlines ignored) and return the bullet count."""
        for ch in text:
            if ch not in ("\r", "\n"):
                self.append(ch, roll_fn=roll_fn)
        return self.bullet_count

    def backspace(self) -> int:
        """Remove the last character and return the resulting bullet count."""
        if self._chars:
            self._chars.pop()
            self._shown.pop()
        return self.bullet_count

    def clear(self) -> None:
        """Drop all tracked characters."""
        self._chars.clear()
        self._shown.clear()

    @property
    def text(self) -> str:
        """The real (unmasked) typed password."""
        return "".join(self._chars)

    @property
    def bullet_count(self) -> int:
        """Number of characters currently rendered as bullets."""
        return sum(1 for s in self._shown if s)

    def display_mask(self, char: str = "•") -> str:
        """Render the visible mask for the current bullet count."""
        return char * self.bullet_count

    def _should_show(self, roll_fn: Callable[[], object] | None) -> bool:
        """Decide whether the character just appended gets a visible bullet."""
        if len(self._chars) <= ALWAYS_SHOWN_LEN:
            return True
        if roll_fn is not None:
            return bool(roll_fn())
        return secrets.randbelow(SHOW_DENOMINATOR) < SHOW_PERCENT
