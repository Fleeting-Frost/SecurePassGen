"""Lightweight 60fps UI animation scheduler with easing curves and color interpolation."""

from __future__ import annotations

import time
import tkinter as tk
from collections.abc import Callable

from .theme import C, pick

# Frame scheduling defaults (call sites may override them per animation).
DEFAULT_INTERVAL_MS = 15
DEFAULT_EASING = "cubic_out"
DEFAULT_COLOR_DURATION_MS = 150

_MILLIS_PER_SECOND = 1000.0
_FALLBACK_COLOR = "#000000"
_BLACK_RGB = (0, 0, 0)
_BACK_OVERSHOOT = 1.5
_BACK_SETTLE = 0.5

_ACTIVE: dict[tuple[int, str], tuple[object, str]] = {}


def ease_linear(t: float) -> float:
    """Ease with constant velocity."""
    return t


def ease_in_cubic(t: float) -> float:
    """Ease in with a cubic curve."""
    return t * t * t


def ease_out_cubic(t: float) -> float:
    """Ease out with a cubic curve."""
    return 1.0 - (1.0 - t) ** 3


def ease_in_out_cubic(t: float) -> float:
    """Ease in and out with a symmetric cubic curve."""
    if t < 0.5:
        return 4.0 * t * t * t
    return 1.0 - ((-2.0 * t + 2.0) ** 3) / 2.0


def ease_out_back(t: float) -> float:
    """Ease out with a slight overshoot past the target."""
    u = t - 1.0
    return 1.0 + _BACK_OVERSHOOT * (u ** 3) + _BACK_SETTLE * (u ** 2)


EASINGS = {
    "linear": ease_linear,
    "cubic_in": ease_in_cubic,
    "cubic_out": ease_out_cubic,
    "cubic_in_out": ease_in_out_cubic,
    "back_out": ease_out_back,
}


def lerp(a: float, b: float, t: float) -> float:
    """Linearly interpolate between `a` and `b` at progress `t`."""
    return a + (b - a) * t


def resolve_color(color: str | tuple[str, str] | list[str]) -> str:
    """Resolve a theme token name or (light, dark) tuple into a #RRGGBB hex string."""
    if isinstance(color, str) and color in C:
        color = C[color]
    resolved = pick(color)
    if isinstance(resolved, str):
        return resolved
    return _FALLBACK_COLOR


def hex_to_rgb(h: str) -> tuple[int, int, int]:
    """Parse a hex color string (#RGB or #RRGGBB) into an RGB tuple."""
    s = h.strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) != 6:
        return _BLACK_RGB
    return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)


def rgb_to_hex(r: float, g: float, b: float) -> str:
    """Convert floating-point RGB channels into a clamped #RRGGBB hex string."""
    ri = max(0, min(255, round(r)))
    gi = max(0, min(255, round(g)))
    bi = max(0, min(255, round(b)))
    return f"#{ri:02X}{gi:02X}{bi:02X}"


def lerp_color(c1: str | tuple[str, str] | list[str], c2: str | tuple[str, str] | list[str], t: float) -> str:
    """Linearly interpolate between two colors (hex strings, theme tuples, or token names)."""
    h1 = resolve_color(c1)
    h2 = resolve_color(c2)
    r1, g1, b1 = hex_to_rgb(h1)
    r2, g2, b2 = hex_to_rgb(h2)
    t_clamped = max(0.0, min(1.0, float(t)))
    return rgb_to_hex(
        lerp(r1, r2, t_clamped),
        lerp(g1, g2, t_clamped),
        lerp(b1, b2, t_clamped),
    )


def _cancel_entry(key: tuple[int, str]) -> None:
    """Drop one animation entry and cancel its pending callback."""
    entry = _ACTIVE.pop(key, None)
    if entry is not None:
        w, job = entry
        try:
            w.after_cancel(job)
        except Exception:
            pass


def _cancel_keys(keys: list[tuple[int, str]]) -> None:
    """Drop the given animation entries and cancel their pending callbacks."""
    for k in keys:
        _cancel_entry(k)


def cancel_anim(widget, channel: str | None = None) -> None:
    """Cancel one animation channel (or all channels) on `widget`."""
    wid = id(widget)
    if channel is not None:
        _cancel_entry((wid, channel))
        return
    _cancel_keys([k for k in _ACTIVE if k[0] == wid])


def _subtree_keys(widget) -> list[tuple[int, str]]:
    """Return animation keys owned by `widget`, its descendants, or already-destroyed widgets."""
    try:
        root_path = str(widget)
    except Exception:
        root_path = ""
    prefix = root_path + "." if root_path else ""
    to_remove: list[tuple[int, str]] = []
    for k, (w, _job) in list(_ACTIVE.items()):
        try:
            if not w.winfo_exists():
                to_remove.append(k)
                continue
            wp = str(w)
            if w is widget or (root_path and (wp == root_path or wp.startswith(prefix))):
                to_remove.append(k)
        except Exception:
            to_remove.append(k)
    return to_remove


def cancel_subtree(widget) -> None:
    """Cancel all active animations belonging to `widget`, its descendants, or already-destroyed widgets."""
    _cancel_keys(_subtree_keys(widget))


def cancel_all() -> None:
    """Cancel every active animation across the entire application."""
    _cancel_keys(list(_ACTIVE.keys()))


def _widget_alive(widget, key: tuple[int, str]) -> bool:
    """Return True when `widget` still exists; drop the animation entry when it does not."""
    try:
        if widget.winfo_exists():
            return True
    except tk.TclError:
        pass
    _ACTIVE.pop(key, None)
    return False


def _progress(start_t: float, dur_s: float) -> float:
    """Return the clamped 0.0..1.0 progress of an animation started at `start_t`."""
    return min(1.0, max(0.0, (time.monotonic() - start_t) / dur_s))


def _schedule_frame(widget, key: tuple[int, str], interval_ms: int, frame: Callable[[], None]) -> None:
    """Schedule the next animation frame, dropping the entry when scheduling fails."""
    try:
        job = widget.after(interval_ms, frame)
        _ACTIVE[key] = (widget, job)
    except tk.TclError:
        _ACTIVE.pop(key, None)


def _complete_animation(key: tuple[int, str], on_done: Callable[[], None] | None) -> None:
    """Drop the animation entry and run `on_done` once the animation has finished."""
    _ACTIVE.pop(key, None)
    if on_done:
        try:
            on_done()
        except tk.TclError:
            pass


def _apply_final(
    value: object,
    apply_fn: Callable[[object], None],
    on_done: Callable[[], None] | None,
) -> None:
    """Apply the final value once and run `on_done`, ignoring widgets destroyed mid-callback."""
    try:
        apply_fn(value)
        if on_done:
            on_done()
    except tk.TclError:
        pass


def _resolve_easing(easing: str) -> Callable[[float], float]:
    """Return the easing function for `easing`, defaulting to cubic-out."""
    return EASINGS.get(easing, ease_out_cubic)


def animate(
    widget,
    channel: str,
    duration_ms: int,
    step_fn: Callable[[float], None],
    easing: str = DEFAULT_EASING,
    on_done: Callable[[], None] | None = None,
    interval_ms: int = DEFAULT_INTERVAL_MS,
) -> None:
    """Schedule a time-based 60fps animation bound to `(widget, channel)`."""
    key = (id(widget), channel)
    cancel_anim(widget, channel)
    if not _widget_alive(widget, key):
        return

    ease_fn = _resolve_easing(easing)
    if duration_ms <= 0:
        _apply_final(1.0, step_fn, on_done)
        return

    start_t = time.monotonic()
    dur_s = duration_ms / _MILLIS_PER_SECOND

    def tick() -> None:
        if not _widget_alive(widget, key):
            return
        raw = _progress(start_t, dur_s)
        try:
            step_fn(ease_fn(raw))
        except tk.TclError:
            _ACTIVE.pop(key, None)
            return
        if raw < 1.0:
            _schedule_frame(widget, key, interval_ms, tick)
        else:
            _complete_animation(key, on_done)

    tick()


def animate_color(
    widget,
    channel: str,
    start_color: str | tuple[str, str] | list[str],
    end_color: str | tuple[str, str] | list[str],
    apply_fn: Callable[[str], None],
    duration_ms: int = DEFAULT_COLOR_DURATION_MS,
    easing: str = DEFAULT_EASING,
    on_done: Callable[[], None] | None = None,
) -> None:
    """Smoothly transition a color property between two colors."""
    s_hex = resolve_color(start_color)
    e_hex = resolve_color(end_color)
    if s_hex.upper() == e_hex.upper():
        _apply_final(e_hex, apply_fn, on_done)
        return
    animate(
        widget,
        channel,
        duration_ms,
        lambda p: apply_fn(lerp_color(s_hex, e_hex, p)),
        easing=easing,
        on_done=on_done,
    )
