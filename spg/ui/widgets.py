"""Reusable animated widgets and Dynamic Island notifications.

The module is organised into functional domains — button styles, leading-icon
rendering, shared animation/IME mixins, animated controls, widget factories,
containers, window chrome, Dynamic-Island notifications and password inputs.

Public class names, constructor signatures and public method names are stable:
they are referenced across ``app``, ``shell``, ``lock_screen``, ``dialogs`` and
the ``pages`` package, so this refactor preserves them verbatim.
"""

from __future__ import annotations

import math
import time
import tkinter as tk

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageFont

from ..core.obfuscate import ObfuscatedBuffer
from ..core.strength import evaluate
from ..platform import win32
from .animator import animate, animate_color, cancel_anim, lerp, lerp_color, resolve_color
from .theme import C, f, mono, pick, scaling

# ── Named constants (magic numbers lifted out for readability) ──

# Animation timing, in milliseconds.
_DUR_HOVER_IN = 135
_DUR_HOVER_OUT = 150
_DUR_PRESS = 65
_DUR_RELEASE = 110
_DUR_FOCUS_BORDER = 160
_DUR_CARD_HOVER = 170
_DUR_CARD_LEAVE = 190
_DUR_PULSE = 240
_DUR_SHAKE_PULSE = 260
_DUR_SHAKE_PULSE_LARGE = 280
_DUR_SWITCH = 150
_DUR_TOAST_COLOR = 150
_DUR_TOAST_SLIDE_IN = 170
_DUR_TOAST_OUT = 140
_DUR_NOTICE_IN = 180
_DUR_NOTICE_OUT = 150
_DUR_METER = 220
_DUR_SHAKE = 220
_DUR_DOT_HOVER = 100
_DUR_DOT_LEAVE = 120
_DUR_DOT_PRESS = 60
_DUR_DOT_RELEASE = 90
_DUR_DOT_DEFAULT = 110

# Animation magnitudes.
_PRESS_DARKEN_FACTOR = 0.16      # button press darkening toward black
_CARD_HOVER_LERP = 0.40          # card border highlight blend toward primary
_SHAKE_AMPLITUDE = 6             # PasswordField shake amplitude (px)
_SHAKE_AMPLITUDE_LARGE = 7       # ObfuscatedPasswordEntry shake amplitude (px)
_SHAKE_CYCLES = 4                # sine cycles across one shake
_SWITCH_SNAP_EPSILON = 0.001     # minimum knob delta worth animating

# English-only IME lock timing.
_IME_REASSERT_DELAY_MS = 20
_IME_RESTORE_DELAY_MS = 25

# Dynamic-Island glass layer & sync-notice policy.
_GLASS_CHILD_ID = 246            # win32 child-glass layer id shared by Toast & NoticeIsland
_NOTICE_MUTE_SECONDS = 7 * 86400 # 7-day sync-notice mute window

# Tk key-event modifier state masks.
_CTRL_MASK = 0x0004
_ALT_MASK = 0x0008
_ALTGR_MASK = 0x20000

# Printable-character bounds for direct text insertion.
_PRINTABLE_MIN = 32              # first printable ASCII code point
_DELETE_CHAR = 127               # DEL, never inserted directly

# Leading-icon rasterization geometry (see _get_icon_alpha_mask / render_aligned_icon).
_ICON_RASTER_PX = 128            # square raster canvas used to probe glyph coverage
_ICON_PROBE_ORIGIN = 24          # inset when drawing the probe glyph
_ICON_FONT_PROBE_SIZE = 48       # font size used while probing coverage
_ICON_HI_MIN = 24                # minimum supersampled canvas edge
_ICON_HI_SCALE = 3               # supersample multiplier over the requested size
_ICON_BOX_MIN = 12               # minimum fitted glyph box
_ICON_BOX_RATIO = 0.80           # fraction of the canvas the fitted glyph box fills
_ICON_OUT_MIN = 16               # minimum output mask edge
_ICON_OUT_SCALE = 2              # output supersample multiplier
_ICON_DEFAULT_SIZE = 16          # default render_aligned_icon size

# AnimatedButton auto-icon sizing.
_ICON_BTN_MIN = 14               # minimum auto-attached icon size on a button
_ICON_BTN_SCALE = 1.25           # button font-size → icon-size ratio
_ICON_BTN_FONT_FALLBACK = 12     # font size assumed when the button font is unknown
_ICON_BTN_SPACING = 5            # icon↔label gap once an icon is auto-attached
_ICON_BTN_FALLBACK = 15          # icon size reused on later text/colour reconfigures

# AnimatedSwitch track geometry (scaled by the window scaling factor).
_SW_TRACK_W = 40
_SW_TRACK_H = 22
_SW_MIN_W = 36
_SW_MIN_H = 20
_SW_PAD = 2

# WindowTrafficLights dot geometry (scaled by the window scaling factor).
_TL_DOT_RADIUS = 7
_TL_DOT_GAP = 8
_TL_PAD = 2
_TL_MIN_RADIUS = 6
_TL_MIN_GAP = 7
_TL_GLYPH_MIN = 2.5              # close/min glyph half-length floor
_TL_GLYPH_SCALE = 0.42           # glyph half-length as a fraction of the dot radius
_TL_LINE_MIN = 1.4               # glyph stroke width floor
_TL_LINE_SCALE = 0.22            # glyph stroke width as a fraction of the dot radius
_TL_HIT_SLACK = 2                # extra px added to the dot radius for hit testing

# Dynamic-Island vertical resting/offscreen positions.
_TOAST_HIDDEN_Y = -36.0
_TOAST_REST_Y = 14.0
_TOAST_OUT_Y = -38.0
_NOTICE_HIDDEN_Y = -52.0
_NOTICE_REST_Y = 14.0
_NOTICE_OUT_Y = -54.0
_NOTICE_RIGHT_INSET = 24         # right-edge x inset used by NoticeIsland

# StrengthMeter idle styling.
_METER_IDLE_COLOR = "#6B7280"


# ── Button style sheet (theme tokens via theme.C; keys & colours are stable) ──
BTN_STYLES = {
    "primary": dict(
        fg_color=C["primary"],
        hover_color=C["primary_h"],
        text_color=("#FFFFFF", "#FFFFFF"),
        text_color_disabled=("#E2E8F0", "#94A3B8"),
        border_width=0,
    ),
    "secondary": dict(
        fg_color=C["card2"],
        hover_color=C["hover"],
        text_color=C["text"],
        border_width=1,
        border_color=C["border"],
    ),
    "danger": dict(
        fg_color=C["danger"],
        hover_color=C["danger_h"],
        text_color=("#FFFFFF", "#FFFFFF"),
        text_color_disabled=("#FEE2E2", "#FCA5A5"),
        border_width=0,
    ),
    "ghost": dict(
        fg_color="transparent",
        hover_color=C["hover"],
        text_color=C["text2"],
        border_width=0,
    ),
    "success": dict(
        fg_color=C["success"],
        hover_color=("#15803D", "#16A34A"),
        text_color=("#FFFFFF", "#FFFFFF"),
        text_color_disabled=("#DCFCE7", "#86EFAC"),
        border_width=0,
    ),
}


# ── Leading-icon splitting & crosshair-aligned rendering ──

_ICON_FONTS: list[ImageFont.FreeTypeFont] | None = None
_ICON_MASK_CACHE: dict[tuple[str, int], Image.Image | None] = {}
_ICON_CTK_CACHE: dict[tuple[str, str, str, int], ctk.CTkImage | None] = {}


def _get_icon_fonts() -> list[ImageFont.FreeTypeFont]:
    """Lazily load and cache the emoji/symbol fonts used to rasterise icon glyphs."""
    global _ICON_FONTS
    if _ICON_FONTS is None:
        fonts = []
        for name in ("seguiemj.ttf", "seguisym.ttf", "msyh.ttc"):
            try:
                fonts.append(ImageFont.truetype(name, _ICON_FONT_PROBE_SIZE))
            except Exception:
                pass
        _ICON_FONTS = fonts
    return _ICON_FONTS


def _is_icon_char(ch: str) -> bool:
    """Return True when `ch` is an emoji/symbol codepoint that may lead a button label."""
    cp = ord(ch)
    if cp in (0xFE0F, 0xFE0E, 0x200D):
        return True
    if cp >= 0x1F000:
        return True
    if 0x2190 <= cp <= 0x2BFF:
        return True
    return ch in {"ℹ"}


def split_leading_icon(text: str) -> tuple[str | None, str]:
    """Split a leading emoji/symbol token from button text (e.g. '📋 复制' -> ('📋', '复制'))."""
    if not text or not isinstance(text, str):
        return None, text or ""
    s = text.lstrip(" ")
    if not s:
        return None, text
    idx = 0
    while idx < len(s) and _is_icon_char(s[idx]):
        idx += 1
    if idx == 0:
        return None, text
    glyph = s[:idx].replace("\ufe0f", "").replace("\ufe0e", "").strip()
    rest = s[idx:]
    if not glyph:
        return None, text
    if not rest:
        # Single standalone icon (e.g. "⟳", "👁", "🙈")
        return glyph, ""
    if rest[0] == " ":
        return glyph, rest.lstrip(" ")
    return None, text


def _get_icon_alpha_mask(glyph: str, size_px: int) -> Image.Image | None:
    """Rasterise `glyph` into an alpha mask cropped and centred on its exact ink box."""
    key = (glyph, size_px)
    if key in _ICON_MASK_CACHE:
        return _ICON_MASK_CACHE[key]
    clean = glyph.replace("\ufe0f", "").replace("\ufe0e", "").strip()
    if not clean:
        return None
    bb = None
    im = None
    for fn in _get_icon_fonts():
        cand = Image.new("L", (_ICON_RASTER_PX, _ICON_RASTER_PX), 0)
        d = ImageDraw.Draw(cand)
        try:
            d.text((_ICON_PROBE_ORIGIN, _ICON_PROBE_ORIGIN), clean, fill=255, font=fn)
            bb = cand.getbbox()
        except Exception:
            bb = None
        if bb:
            im = cand
            break
    if im is None or not bb:
        _ICON_MASK_CACHE[key] = None
        return None
    crop = im.crop(bb)
    cw, ch = crop.size
    hi_px = max(_ICON_HI_MIN, size_px * _ICON_HI_SCALE)
    target_box = max(_ICON_BOX_MIN, round(hi_px * _ICON_BOX_RATIO))
    scale = min(target_box / max(1, cw), target_box / max(1, ch))
    nw = max(1, round(cw * scale))
    nh = max(1, round(ch * scale))
    resized = crop.resize((nw, nh), Image.LANCZOS)
    canvas = Image.new("L", (hi_px, hi_px), 0)
    ox = (hi_px - nw) // 2
    oy = (hi_px - nh) // 2
    canvas.paste(resized, (ox, oy))
    out_px = max(_ICON_OUT_MIN, size_px * _ICON_OUT_SCALE)
    mask = canvas.resize((out_px, out_px), Image.LANCZOS)
    _ICON_MASK_CACHE[key] = mask
    return mask


def _hex_to_rgb(hex_str: str) -> tuple[int, int, int]:
    """Parse a #RRGGBB hex string to RGB, defaulting to white on any malformed input."""
    h = hex_str.lstrip("#")
    if len(h) == 6:
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return (255, 255, 255)


def _color_pair_hex(color_spec: str | tuple[str, str] | list[str]) -> tuple[str, str]:
    """Resolve a colour spec into a concrete (light, dark) pair of #RRGGBB hex strings."""
    if isinstance(color_spec, str) and color_spec in C:
        color_spec = C[color_spec]
    if isinstance(color_spec, (tuple, list)) and len(color_spec) >= 2:
        c0, c1 = str(color_spec[0]), str(color_spec[1])
        return (c0 if c0.startswith("#") else "#FFFFFF", c1 if c1.startswith("#") else "#FFFFFF")
    if isinstance(color_spec, str) and color_spec.startswith("#"):
        return (color_spec, color_spec)
    resolved = resolve_color(color_spec)
    return (resolved, resolved)


def _tint_image(mask: Image.Image, rgb: tuple[int, int, int]) -> Image.Image:
    """Return an RGBA image that paints `mask`'s alpha with the given RGB colour."""
    rgba = Image.new("RGBA", mask.size, (*rgb, 0))
    rgba.putalpha(mask)
    return rgba


def render_aligned_icon(glyph: str, text_color, size_px: int = _ICON_DEFAULT_SIZE) -> ctk.CTkImage | None:
    """Render an emoji/symbol cropped to its exact ink center so icon & CJK text sit on one horizontal line."""
    light_hex, dark_hex = _color_pair_hex(text_color)
    cache_key = (glyph, light_hex.upper(), dark_hex.upper(), size_px)
    if cache_key in _ICON_CTK_CACHE:
        return _ICON_CTK_CACHE[cache_key]
    mask = _get_icon_alpha_mask(glyph, size_px)
    if mask is None:
        _ICON_CTK_CACHE[cache_key] = None
        return None

    im_light = _tint_image(mask, _hex_to_rgb(light_hex))
    im_dark = im_light if dark_hex.upper() == light_hex.upper() else _tint_image(mask, _hex_to_rgb(dark_hex))
    ctk_img = ctk.CTkImage(light_image=im_light, dark_image=im_dark, size=(size_px, size_px))
    _ICON_CTK_CACHE[cache_key] = ctk_img
    return ctk_img


def _parent_bg(widget, fallback=C["card"]):
    """Walk up the widget tree for the nearest opaque background colour token."""
    cur = getattr(widget, "master", None)
    while cur is not None:
        try:
            fg = cur.cget("fg_color")
            if fg and fg != "transparent":
                return fg
        except Exception:
            pass
        cur = getattr(cur, "master", None)
    return fallback


# ── Shared animation, teardown & IME mixins ──


def _cancel_anims_on_destroy(widget, ev) -> bool:
    """Cancel `widget`'s animations on a Destroy event aimed at itself (not a descendant).

    Returns True when the event targeted `widget` (and its animations were cancelled),
    or False when the event came from a child widget and should be ignored.
    """
    if ev is not None and ev.widget is not widget:
        return False
    cancel_anim(widget)
    return True


def _apply_child_glass(widget) -> None:
    """Enable the Win32 child-glass layer on `widget`, ignoring any failure."""
    try:
        if widget.winfo_exists():
            win32.set_child_glass(
                widget.winfo_id(), _GLASS_CHILD_ID, enabled=True, colorkey_ref=win32.GLASS_COLORKEY_REF
            )
    except Exception:
        pass


class _BorderGlowMixin:
    """Shared animated border-colour glow for focus- and hover-highlight widgets.

    Concrete widgets own the resting/engaged state (`_base_border`, `_cur_border`,
    `_animating_border`) and drive the animation; the mixin only paints colours.
    """

    def _apply_border(self, hex_color: str) -> None:
        """Paint `hex_color` onto the border without re-triggering the configure guard."""
        if not self.winfo_exists():
            return
        self._cur_border = hex_color
        self._animating_border = True
        try:
            super().configure(border_color=hex_color)
        except tk.TclError:
            pass
        finally:
            self._animating_border = False


class _ImeLockMixin:
    """Shared English-only IME lock lifecycle for password-style entry frames.

    Concrete widgets supply `_on_focus_in` / `_on_focus_out` and wire the lifecycle
    through `_bind_ime_lifecycle`; the mixin owns job bookkeeping and teardown.
    """

    def _cancel_after(self, job) -> None:
        """Cancel a pending `after` job, ignoring already-fired or destroyed jobs."""
        if job:
            try:
                self.after_cancel(job)
            except Exception:
                pass

    def _bind_ime_lifecycle(self, inner) -> None:
        """Tag `inner` as IME-locked and bind the focus/destroy hooks that enforce it."""
        inner._spg_no_ime = True
        inner.bind("<FocusIn>", self._on_focus_in, add="+")
        inner.bind("<FocusOut>", self._on_focus_out, add="+")
        inner.bind("<Destroy>", self._on_destroy, add="+")

    def _lock_ime_and_reschedule(self, inner) -> None:
        """Disable the IME on `inner` now and re-assert the lock shortly after focus settles."""
        win32.apply_widget_ime(inner, False)
        self._cancel_after(self._ime_in_job)
        self._ime_in_job = self.after(
            _IME_REASSERT_DELAY_MS,
            lambda: self.winfo_exists() and win32.apply_widget_ime(inner, False),
        )

    def _schedule_ime_restore(self) -> None:
        """Schedule an IME restore once focus has settled outside the entry."""
        self._cancel_after(self._ime_out_job)
        self._ime_out_job = self.after(_IME_RESTORE_DELAY_MS, self._maybe_restore_ime)

    def _cancel_ime_jobs(self) -> None:
        """Cancel any pending IME re-assert or restore jobs."""
        for attr in ("_ime_in_job", "_ime_out_job"):
            job = getattr(self, attr, None)
            if job:
                self._cancel_after(job)
                setattr(self, attr, None)

    def _maybe_restore_ime(self) -> None:
        """Restore the IME on the toplevel unless focus moved to another locked entry."""
        self._ime_out_job = None
        if not self.winfo_exists():
            return
        try:
            top = self.winfo_toplevel()
            cur = top.focus_get()
            if cur is not None and getattr(cur, "_spg_no_ime", False):
                return
            win32.apply_widget_ime(top, True)
        except Exception:
            pass

    def _on_destroy(self, _ev=None) -> None:
        """Cancel IME jobs, drop animations and restore the IME when the entry is destroyed."""
        self._cancel_ime_jobs()
        cancel_anim(self)
        try:
            top = self.winfo_toplevel()
            if top.winfo_exists():
                win32.apply_widget_ime(top, True)
        except Exception:
            pass

# ── Animated controls ──


class AnimatedButton(ctk.CTkButton):
    """CTkButton with 60fps color interpolation on hover/press and crosshair-aligned icon+text."""

    def __init__(self, master, **kw):
        self._base_fg = kw.get("fg_color", C["primary"])
        self._hover_fg = kw.get("hover_color", C["primary_h"])
        self._raw_text = kw.get("text", "")
        self._text_color_spec = kw.get("text_color", ("#FFFFFF", "#FFFFFF"))
        self._auto_icon = kw.pop("auto_icon", True) and ("image" not in kw or kw.get("image") is None)
        self._icon_size = kw.pop("icon_size", None)
        if self._auto_icon:
            self._setup_auto_icon(kw)
        self._animating_style = False
        self._hovered = False
        kw["hover"] = False
        kw.setdefault("cursor", "hand2")
        super().__init__(master, **kw)
        self._cur_fg = self._effective_base_fg()
        self.bind("<Enter>", self._on_hover_enter, add="+")
        self.bind("<Leave>", self._on_hover_leave, add="+")
        self.bind("<ButtonPress-1>", self._anim_press, add="+")
        self.bind("<ButtonRelease-1>", self._anim_release, add="+")
        self.bind("<Destroy>", self._on_btn_destroy, add="+")

    def _setup_auto_icon(self, kw: dict) -> None:
        """Attach a crosshair-aligned leading icon, splitting it off the label text into `kw`."""
        font_spec = kw.get("font")
        fsize = font_spec[1] if isinstance(font_spec, (tuple, list)) and len(font_spec) >= 2 else _ICON_BTN_FONT_FALLBACK
        isz = self._icon_size or max(_ICON_BTN_MIN, round(fsize * _ICON_BTN_SCALE))
        self._icon_size = isz
        glyph, clean_txt = split_leading_icon(self._raw_text)
        if glyph:
            icon_img = render_aligned_icon(glyph, self._text_color_spec, size_px=isz)
            if icon_img is not None:
                kw["image"] = icon_img
                kw["text"] = clean_txt
                kw.setdefault("compound", "left")
                if clean_txt and not kw.get("width"):
                    kw.setdefault("border_spacing", _ICON_BTN_SPACING)

    def _on_btn_destroy(self, ev=None) -> None:
        """Cancel this button's hover/press animations when it is destroyed."""
        _cancel_anims_on_destroy(self, ev)

    def _click_animation(self):
        """Run the base click animation, tolerating a widget destroyed mid-callback."""
        try:
            if not self.winfo_exists():
                return
            super()._click_animation()
        except tk.TclError:
            pass

    def _on_enter(self, event=None):
        """Proxy the base hover-enter, tolerating a widget destroyed mid-callback."""
        try:
            if not self.winfo_exists():
                return
            super()._on_enter(event)
        except tk.TclError:
            pass

    def _on_leave(self, event=None):
        """Proxy the base hover-leave, tolerating a widget destroyed mid-callback."""
        try:
            if not self.winfo_exists():
                return
            super()._on_leave(event)
        except tk.TclError:
            pass

    def _effective_base_fg(self) -> str:
        """Resolve the idle foreground, substituting the parent background for 'transparent'."""
        if self._base_fg == "transparent":
            return resolve_color(_parent_bg(self))
        return resolve_color(self._base_fg)

    def _apply_fg(self, hex_color: str) -> None:
        """Paint `hex_color` onto the button foreground without re-triggering the configure guard."""
        if not self.winfo_exists():
            return
        self._cur_fg = hex_color
        self._animating_style = True
        try:
            super().configure(fg_color=hex_color)
        except tk.TclError:
            pass
        finally:
            self._animating_style = False

    def cget(self, attribute_name: str):
        """Report the original (pre-icon-split) text while auto-icon mode is active."""
        if attribute_name == "text" and self._auto_icon:
            return self._raw_text
        return super().cget(attribute_name)

    def configure(self, require_redraw=False, **kwargs):
        """Track colour/text overrides and refresh the auto-attached leading icon when needed."""
        if not self._animating_style:
            if "fg_color" in kwargs:
                self._base_fg = kwargs["fg_color"]
                if not self._hovered:
                    self._cur_fg = self._effective_base_fg()
            if "hover_color" in kwargs:
                self._hover_fg = kwargs["hover_color"]
            if "text_color" in kwargs:
                self._text_color_spec = kwargs["text_color"]
            if "text" in kwargs:
                self._raw_text = kwargs["text"]
            if self._auto_icon and ("text" in kwargs or "text_color" in kwargs) and "image" not in kwargs:
                isz = self._icon_size or _ICON_BTN_FALLBACK
                glyph, clean_txt = split_leading_icon(self._raw_text)
                if glyph:
                    icon_img = render_aligned_icon(glyph, self._text_color_spec, size_px=isz)
                    if icon_img is not None:
                        kwargs["image"] = icon_img
                        kwargs["text"] = clean_txt
                    else:
                        kwargs["image"] = None
                        kwargs["text"] = self._raw_text
                else:
                    kwargs["image"] = None
                    kwargs["text"] = self._raw_text
        return super().configure(require_redraw=require_redraw, **kwargs)

    def _set_appearance_mode(self, mode_string):
        """Re-seed the base foreground and cancel fg animation on an appearance-mode change."""
        cancel_anim(self, "fg")
        self._hovered = False
        try:
            self._fg_color = self._check_color_type(self._base_fg, transparency=True)
        except Exception:
            pass
        super()._set_appearance_mode(mode_string)
        self._cur_fg = self._effective_base_fg()

    def _on_hover_enter(self, _ev=None):
        """Tween the foreground toward the hover colour."""
        try:
            if not self.winfo_exists() or str(self.cget("state")) == "disabled":
                return
        except tk.TclError:
            return
        self._hovered = True
        start = self._effective_base_fg() if self._cur_fg == "transparent" else self._cur_fg
        animate_color(self, "fg", start, self._hover_fg, self._apply_fg, duration_ms=_DUR_HOVER_IN)

    def _on_hover_leave(self, _ev=None):
        """Tween the foreground back to the idle colour, restoring transparency when needed."""
        self._hovered = False
        try:
            if not self.winfo_exists() or str(self.cget("state")) == "disabled":
                return
        except tk.TclError:
            return
        start = self._effective_base_fg() if self._cur_fg == "transparent" else self._cur_fg
        end = self._effective_base_fg()

        def done():
            if self._base_fg == "transparent" and not self._hovered and self.winfo_exists():
                self._animating_style = True
                try:
                    super(AnimatedButton, self).configure(fg_color="transparent")
                except tk.TclError:
                    pass
                finally:
                    self._animating_style = False
                self._cur_fg = end

        animate_color(self, "fg", start, end, self._apply_fg, duration_ms=_DUR_HOVER_OUT, on_done=done)

    def _anim_press(self, _ev=None):
        """Darken the foreground toward black for the press feedback."""
        try:
            if not self.winfo_exists() or str(self.cget("state")) == "disabled":
                return
        except tk.TclError:
            return
        target = lerp_color(self._cur_fg, "#000000", _PRESS_DARKEN_FACTOR)
        animate_color(self, "fg", self._cur_fg, target, self._apply_fg, duration_ms=_DUR_PRESS)

    def _anim_release(self, _ev=None):
        """Return the foreground to the hover or idle colour after a press, restoring transparency."""
        try:
            if not self.winfo_exists() or str(self.cget("state")) == "disabled":
                return
        except tk.TclError:
            return
        target = self._hover_fg if self._hovered else self._effective_base_fg()

        def done():
            if not self._hovered and self._base_fg == "transparent" and self.winfo_exists():
                self._animating_style = True
                try:
                    super(AnimatedButton, self).configure(fg_color="transparent")
                except tk.TclError:
                    pass
                finally:
                    self._animating_style = False

        animate_color(self, "fg", self._cur_fg, target, self._apply_fg, duration_ms=_DUR_RELEASE, on_done=done)


class AnimatedEntry(_BorderGlowMixin, ctk.CTkEntry):
    """CTkEntry with smooth focus border glow and pulse feedback."""

    def __init__(self, master, **kw):
        self._base_border = kw.get("border_color", C["border"])
        self._animating_border = False
        self._focused = False
        super().__init__(master, **kw)
        self._cur_border = resolve_color(self._base_border)
        self._entry.bind("<FocusIn>", self._on_focus_in_anim, add="+")
        self._entry.bind("<FocusOut>", self._on_focus_out_anim, add="+")
        self.bind("<Destroy>", self._on_entry_destroy, add="+")

    def _on_entry_destroy(self, ev=None) -> None:
        """Cancel this entry's border animation when it is destroyed."""
        _cancel_anims_on_destroy(self, ev)

    def configure(self, require_redraw=False, **kwargs):
        """Track border-colour overrides, refreshing the resting border while unfocused."""
        if not self._animating_border and "border_color" in kwargs:
            self._base_border = kwargs["border_color"]
            if not self._focused:
                self._cur_border = resolve_color(self._base_border)
        return super().configure(require_redraw=require_redraw, **kwargs)

    def _set_appearance_mode(self, mode_string):
        """Re-seed the resting border (primary when focused) on an appearance-mode change."""
        cancel_anim(self, "border")
        target = C["primary"] if self._focused else self._base_border
        try:
            self._border_color = self._check_color_type(target)
        except Exception:
            pass
        super()._set_appearance_mode(mode_string)
        self._cur_border = resolve_color(target)

    def _on_focus_in_anim(self, _ev=None):
        """Glow the border toward the primary accent on focus."""
        if not self.winfo_exists():
            return
        self._focused = True
        animate_color(self, "border", self._cur_border, C["primary"], self._apply_border, duration_ms=_DUR_FOCUS_BORDER)

    def _on_focus_out_anim(self, _ev=None):
        """Return the border to its resting colour once focus leaves."""
        self._focused = False
        if not self.winfo_exists():
            return

        def done():
            if not self._focused and self.winfo_exists():
                self._animating_border = True
                try:
                    super(AnimatedEntry, self).configure(border_color=self._base_border)
                except tk.TclError:
                    pass
                finally:
                    self._animating_border = False

        animate_color(self, "border", self._cur_border, self._base_border, self._apply_border,
                      duration_ms=_DUR_FOCUS_BORDER, on_done=done)

    def pulse_border(self, accent=None, duration_ms: int = _DUR_PULSE) -> None:
        """Flash the border to `accent` then settle back to the focused or resting colour."""
        if not self.winfo_exists():
            return
        target_end = C["primary"] if self._focused else self._base_border
        accent_c = accent or C["primary"]
        self._apply_border(resolve_color(accent_c))

        def done():
            if self.winfo_exists():
                self._animating_border = True
                try:
                    super(AnimatedEntry, self).configure(border_color=target_end)
                except tk.TclError:
                    pass
                finally:
                    self._animating_border = False
                self._cur_border = resolve_color(target_end)

        animate_color(self, "border", accent_c, target_end, self._apply_border,
                      duration_ms=duration_ms, on_done=done)

class AnimatedSwitch(ctk.CTkFrame):
    """Smooth 60fps animated toggle switch with sliding knob and track color interpolation."""

    _TRACK_OFF = ("#CBD5E1", "#334155")
    _TRACK_OFF_HOVER = ("#94A3B8", "#475569")
    _KNOB = ("#FFFFFF", "#F8FAFC")

    def __init__(
        self,
        master,
        text: str = "",
        variable=None,
        command=None,
        progress_color=None,
        text_color=None,
        font=None,
        onvalue=True,
        offvalue=False,
        state: str = "normal",
        **kw,
    ):
        super().__init__(master, fg_color="transparent", **kw)
        self._var = variable if variable is not None else ctk.BooleanVar(value=False)
        self._command = command
        self._onvalue = onvalue
        self._offvalue = offvalue
        self._state = state
        self._progress_color = progress_color if progress_color is not None else C["primary"]
        self._text_color = text_color if text_color is not None else C["text"]
        self._bg_token = _parent_bg(self, fallback=C["card"])
        self._hovered = False

        is_on = self._is_on()
        self._pos = 1.0 if is_on else 0.0

        self._build_switch(master, text, font)
        self._draw_switch()
        self._bind_events()

        self._trace_id = None
        try:
            self._trace_id = self._var.trace_add("write", self._on_var_write)
        except Exception:
            self._trace_id = None
        self.bind("<Destroy>", self._on_sw_destroy, add="+")

    def _build_switch(self, master, text: str, font) -> None:
        """Compute scaled geometry and lay out the track canvas and label."""
        sc = scaling(master)
        self._cw = max(_SW_MIN_W, round(_SW_TRACK_W * sc))
        self._ch = max(_SW_MIN_H, round(_SW_TRACK_H * sc))
        self._pad = max(_SW_PAD, round(_SW_PAD * sc))

        self._sw_canvas = tk.Canvas(
            self,
            width=self._cw,
            height=self._ch,
            highlightthickness=0,
            bd=0,
            bg=pick(self._bg_token),
            cursor="hand2" if self._state == "normal" else "arrow",
        )
        self._sw_canvas.pack(side="left", pady=1)

        self._label = ctk.CTkLabel(
            self,
            text=text,
            font=font or f(12),
            text_color=self._text_color,
            anchor="w",
            cursor="hand2" if self._state == "normal" else "arrow",
        )
        self._label.pack(side="left", padx=(10, 0))

    def _bind_events(self) -> None:
        """Wire click and hover handlers onto the switch, its canvas and its label."""
        for target in (self, self._sw_canvas, self._label):
            target.bind("<ButtonRelease-1>", self._on_click, add="+")
            target.bind("<Enter>", self._on_enter, add="+")
            target.bind("<Leave>", self._on_leave, add="+")
        if hasattr(self._label, "_label"):
            self._label._label.bind("<ButtonRelease-1>", self._on_click, add="+")
            self._label._label.bind("<Enter>", self._on_enter, add="+")
            self._label._label.bind("<Leave>", self._on_leave, add="+")

    def _is_on(self) -> bool:
        """Return True when the tracked variable currently equals the 'on' value."""
        try:
            val = self._var.get()
            if isinstance(self._onvalue, bool):
                return bool(val) == self._onvalue
            return val == self._onvalue
        except Exception:
            return False

    def _on_sw_destroy(self, ev=None) -> None:
        """Cancel animations and detach the variable trace when the switch is destroyed."""
        if not _cancel_anims_on_destroy(self, ev):
            return
        if self._trace_id is not None:
            try:
                self._var.trace_remove("write", self._trace_id)
            except Exception:
                pass
            self._trace_id = None

    def _draw_switch(self) -> None:
        """Repaint the pill track and sliding knob for the current animation position."""
        cv = getattr(self, "_sw_canvas", None)
        if cv is None or not cv.winfo_exists():
            return
        try:
            cv.configure(bg=pick(self._bg_token))
        except tk.TclError:
            return
        w, h, p = self._cw, self._ch, self._pad
        r = h / 2.0
        t = max(0.0, min(1.0, self._pos))
        off_tok = self._TRACK_OFF_HOVER if (self._hovered and self._state == "normal") else self._TRACK_OFF
        track_col = lerp_color(off_tok, self._progress_color, t)
        knob_col = pick(self._KNOB)

        cv.delete("all")
        # Rounded pill track: left semicircle + right semicircle + middle rectangle
        cv.create_oval(0, 0, h, h, fill=track_col, outline="")
        cv.create_oval(w - h, 0, w, h, fill=track_col, outline="")
        cv.create_rectangle(r, 0, w - r, h, fill=track_col, outline="")

        # Sliding circular knob
        kd = h - 2 * p
        travel = max(0.0, (w - h))
        kx0 = p + travel * t
        ky0 = p
        cv.create_oval(kx0, ky0, kx0 + kd, ky0 + kd, fill=knob_col, outline="")

    def _animate_to(self, target_on: bool) -> None:
        """Animate the knob toward the on/off position, snapping when already in place."""
        if not self.winfo_exists():
            return
        start_pos = self._pos
        end_pos = 1.0 if target_on else 0.0
        if abs(end_pos - start_pos) < _SWITCH_SNAP_EPSILON:
            self._pos = end_pos
            self._draw_switch()
            return

        def step(p: float):
            self._pos = lerp(start_pos, end_pos, p)
            self._draw_switch()

        animate(self, "switch_pos", _DUR_SWITCH, step, easing="cubic_out")

    def _on_var_write(self, *_args) -> None:
        """Animate to match the tracked variable after an external write."""
        if not self.winfo_exists():
            return
        self._animate_to(self._is_on())

    def _on_click(self, _ev=None):
        """Toggle the switch on a click while in the normal state."""
        if self._state != "normal" or not self.winfo_exists():
            return
        self.toggle()

    def _on_enter(self, _ev=None):
        """Highlight the track on hover while in the normal state."""
        if self._state != "normal" or self._hovered:
            return
        self._hovered = True
        self._draw_switch()

    def _on_leave(self, _ev=None):
        """Drop the hover highlight unless the pointer is still inside the widget bounds."""
        try:
            if not self.winfo_exists():
                return
            px, py = self.winfo_pointerxy()
            rx, ry = self.winfo_rootx(), self.winfo_rooty()
            if rx <= px <= rx + self.winfo_width() and ry <= py <= ry + self.winfo_height():
                return
        except Exception:
            pass
        if self._hovered:
            self._hovered = False
            self._draw_switch()

    def toggle(self) -> None:
        """Flip the tracked variable to the opposite value and fire the command."""
        new_val = self._offvalue if self._is_on() else self._onvalue
        self._var.set(new_val)
        if self._command is not None:
            self._command()

    def select(self) -> None:
        """Set the tracked variable to the 'on' value."""
        self._var.set(self._onvalue)

    def deselect(self) -> None:
        """Set the tracked variable to the 'off' value."""
        self._var.set(self._offvalue)

    def get(self):
        """Return the current tracked variable value."""
        return self._var.get()

    def _draw(self, no_color_updates=False):
        """Repaint the track after the base frame redraw."""
        super()._draw(no_color_updates=no_color_updates)
        if hasattr(self, "_sw_canvas") and self._sw_canvas.winfo_exists():
            self._draw_switch()

    def _set_appearance_mode(self, mode_string):
        """Repaint the track after the base appearance-mode change."""
        super()._set_appearance_mode(mode_string)
        if hasattr(self, "_sw_canvas") and self._sw_canvas.winfo_exists():
            self._draw_switch()


class SegmentedControl(ctk.CTkSegmentedButton):
    """CTkSegmentedButton that keeps selected segment text white (#FFFFFF) in both light & dark modes."""

    def _select_button_by_value(self, value: str):
        """Force the freshly selected segment's text to stay white."""
        super()._select_button_by_value(value)
        btn = self._buttons_dict.get(value)
        if btn is not None:
            btn.configure(text_color=("#FFFFFF", "#FFFFFF"))

    def _unselect_button_by_value(self, value: str):
        """Restore the normal theme text colour on a deselected segment."""
        super()._unselect_button_by_value(value)
        btn = self._buttons_dict.get(value)
        if btn is not None:
            btn.configure(text_color=C["text"])

    def _create_buttons_from_values(self):
        """Re-assert per-segment text colours (white when selected) after a rebuild."""
        super()._create_buttons_from_values()
        for val, btn in self._buttons_dict.items():
            if val == self._current_value:
                btn.configure(text_color=("#FFFFFF", "#FFFFFF"))
            else:
                btn.configure(text_color=C["text"])

# ── Widget factory helpers ──


def button(master, text, command=None, kind="primary", width=0, height=36, size=12, **kw):
    """Create an AnimatedButton styled from ``BTN_STYLES[kind]``."""
    opts = dict(BTN_STYLES[kind])
    opts.update(kw)
    return AnimatedButton(master, text=text, command=command, height=height, corner_radius=8,
                          font=f(size, "bold" if kind in ("primary", "danger", "success") else "normal"),
                          width=width or 0, **opts)


def label(master, text="", size=12, color="text", weight="normal", **kw):
    """Create a themed CTkLabel using the design-token colour `color`."""
    return ctk.CTkLabel(master, text=text, font=f(size, weight), text_color=C.get(color, color), **kw)


def entry(master, placeholder="", show="", width=200, height=38, font=None, **kw):
    """Create an AnimatedEntry with themed border, background and text colours."""
    text_color = kw.pop("text_color", C["text"])
    return AnimatedEntry(master, placeholder_text=placeholder, show=show, width=width, height=height,
                         corner_radius=8, border_width=1, border_color=C["border"], fg_color=C["input"],
                         text_color=text_color, font=font or f(12), **kw)


def checkbox(master, text, variable, command=None):
    """Create a themed CTkCheckBox bound to `variable`."""
    return ctk.CTkCheckBox(master, text=text, variable=variable, command=command, font=f(12),
                           text_color=C["text"], fg_color=C["primary"], hover_color=C["primary_h"],
                           border_color=C["border"], checkbox_width=20, checkbox_height=20, corner_radius=5)


def switch(master, text, variable, command=None):
    """Create an AnimatedSwitch bound to `variable` with themed colours."""
    return AnimatedSwitch(master, text=text, variable=variable, command=command, font=f(12),
                          text_color=C["text"], progress_color=C["primary"], onvalue=True, offvalue=False)


def option_menu(master, values, command=None, variable=None, width=160):
    """Create a themed CTkOptionMenu."""
    return ctk.CTkOptionMenu(master, values=values, command=command, variable=variable, width=width, height=34,
                             corner_radius=8, font=f(12), dropdown_font=f(12), fg_color=C["card2"],
                             button_color=C["card2"], button_hover_color=C["hover"], text_color=C["text"],
                             dropdown_fg_color=C["card"], dropdown_hover_color=C["hover"],
                             dropdown_text_color=C["text"])


def segmented(master, values, command=None, variable=None):
    """Create a themed SegmentedControl that keeps selected-segment text white."""
    return SegmentedControl(
        master,
        values=values,
        command=command,
        variable=variable,
        height=34,
        font=f(12),
        corner_radius=8,
        fg_color=C["card2"],
        unselected_color=C["card2"],
        unselected_hover_color=C["hover"],
        selected_color=C["primary"],
        selected_hover_color=C["primary_h"],
        text_color=C["text"],
    )


def divider(master, pady=(10, 10)):
    """Create a 1px themed horizontal divider line."""
    line = ctk.CTkFrame(master, height=1, fg_color=C["border"], corner_radius=0)
    line.pack(fill="x", pady=pady)
    return line


# ── Cards & containers ──


class Card(_BorderGlowMixin, ctk.CTkFrame):
    """Bordered content card with a hover border highlight and optional glass backdrop."""

    def __init__(
        self,
        master,
        title: str | None = None,
        subtitle: str | None = None,
        pad=16,
        glass: bool = True,
        hover_highlight: bool = True,
        **kw,
    ):
        owner_app = getattr(master, "app", None)
        is_backdrop_host = glass and owner_app is not None and hasattr(master, "refresh_backdrop")
        if is_backdrop_host:
            bg_c = owner_app.glass_bg_color() if hasattr(owner_app, "glass_bg_color") else C["bg"]
            kw.setdefault("bg_color", bg_c)
            kw.setdefault("border_color", ("#CBD5E1", "#334460"))
        else:
            kw.setdefault("border_color", C["border"])
        self._base_border = kw["border_color"]
        self._animating_border = False
        self._hovered = False
        self._cur_border = resolve_color(self._base_border)
        super().__init__(master, fg_color=C["card"], corner_radius=12, border_width=1, **kw)
        if is_backdrop_host:
            owner_app.register_glass(self, page=master)
        if hover_highlight:
            self.bind("<Enter>", self._on_card_enter, add="+")
            self.bind("<Leave>", self._on_card_leave, add="+")
        self.bind("<Destroy>", self._on_card_destroy, add="+")
        self.body = ctk.CTkFrame(self, fg_color="transparent")
        self.body.pack(fill="both", expand=True, padx=pad, pady=pad)
        if title:
            self._build_header(self.body, title, subtitle)

    def _build_header(self, body, title: str, subtitle: str | None) -> None:
        """Lay out the bold title and optional muted subtitle into a header row."""
        head = ctk.CTkFrame(body, fg_color="transparent")
        head.pack(fill="x", pady=(0, 10))
        label(head, title, 14, weight="bold").pack(side="left")
        if subtitle:
            label(head, subtitle, 11, "text3").pack(side="left", padx=(10, 0))
        self.head = head

    def _on_card_destroy(self, ev=None) -> None:
        """Cancel this card's border animation when it is destroyed."""
        _cancel_anims_on_destroy(self, ev)

    def configure(self, require_redraw=False, **kwargs):
        """Track border-colour overrides, refreshing the resting border while not hovered."""
        if not self._animating_border and "border_color" in kwargs:
            self._base_border = kwargs["border_color"]
            if not self._hovered:
                self._cur_border = resolve_color(self._base_border)
        return super().configure(require_redraw=require_redraw, **kwargs)

    def _set_appearance_mode(self, mode_string):
        """Re-seed the resting border on an appearance-mode change."""
        cancel_anim(self, "card_border")
        self._hovered = False
        try:
            self._border_color = self._check_color_type(self._base_border)
        except Exception:
            pass
        super()._set_appearance_mode(mode_string)
        self._cur_border = resolve_color(self._base_border)

    def _on_card_enter(self, _ev=None):
        """Highlight the border toward the primary accent on hover."""
        if self._hovered or not self.winfo_exists():
            return
        self._hovered = True
        target = lerp_color(self._base_border, C["primary"], _CARD_HOVER_LERP)
        animate_color(self, "card_border", self._cur_border, target, self._apply_border, duration_ms=_DUR_CARD_HOVER)

    def _on_card_leave(self, _ev=None):
        """Return the border to its resting colour once the pointer leaves the card."""
        try:
            if not self.winfo_exists():
                return
            w = self.winfo_containing(self.winfo_pointerx(), self.winfo_pointery())
            if w is not None and (w is self or str(w).startswith(str(self) + ".")):
                return
        except Exception:
            pass
        if not self._hovered:
            return
        self._hovered = False

        def done():
            if not self._hovered and self.winfo_exists():
                self._animating_border = True
                try:
                    super(Card, self).configure(border_color=self._base_border)
                except tk.TclError:
                    pass
                finally:
                    self._animating_border = False

        animate_color(self, "card_border", self._cur_border, self._base_border, self._apply_border,
                      duration_ms=_DUR_CARD_LEAVE, on_done=done)

    def pulse_border(self, accent=None, duration_ms: int = _DUR_PULSE) -> None:
        """Flash the border to `accent` then settle back to the hover or resting colour."""
        if not self.winfo_exists():
            return
        accent_c = accent or C["primary"]
        self._apply_border(resolve_color(accent_c))
        end_c = lerp_color(self._base_border, C["primary"], _CARD_HOVER_LERP) if self._hovered else self._base_border

        def done():
            if self.winfo_exists() and not self._hovered:
                self._animating_border = True
                try:
                    super(Card, self).configure(border_color=self._base_border)
                except tk.TclError:
                    pass
                finally:
                    self._animating_border = False
                self._cur_border = resolve_color(self._base_border)

        animate_color(self, "card_border", accent_c, end_c, self._apply_border,
                      duration_ms=duration_ms, on_done=done)


class PageHeader(ctk.CTkFrame):
    """Transparent page header with a title/subtitle block on the left and an actions slot on the right."""

    def __init__(self, master, title: str, subtitle: str = ""):
        super().__init__(master, fg_color="transparent")
        left = ctk.CTkFrame(self, fg_color="transparent")
        left.pack(side="left", fill="y")
        label(left, title, 22, weight="bold").pack(anchor="w")
        if subtitle:
            label(left, subtitle, 12, "text2").pack(anchor="w", pady=(2, 0))
        self.actions = ctk.CTkFrame(self, fg_color="transparent")
        self.actions.pack(side="right")

# ── Window chrome ──


class WindowTrafficLights(tk.Canvas):
    """Flicker-free single-canvas macOS-style close (red) and minimize (yellow) dots."""

    _DOTS = {
        "close": {
            "base": "#FF5F56",
            "hover": "#E0443E",
            "press": "#C23630",
            "ring": "#D94A42",
            "glyph": "#4C0B08",
        },
        "min": {
            "base": "#FFBD2E",
            "hover": "#DEA123",
            "press": "#BA8316",
            "ring": "#D49B20",
            "glyph": "#5C3D00",
        },
    }

    def __init__(self, master, app, bg_color=None, on_close=None, on_minimize=None, **kw):
        self.app = app
        self._on_close = on_close
        self._on_minimize = on_minimize
        self._bg_token = bg_color if bg_color is not None else _parent_bg(master, fallback=C["sidebar"])
        sc = scaling(master)
        self._r = max(_TL_MIN_RADIUS, round(_TL_DOT_RADIUS * sc))
        self._gap = max(_TL_MIN_GAP, round(_TL_DOT_GAP * sc))
        self._pad = max(_TL_PAD, round(_TL_PAD * sc))
        d = self._r * 2
        w = self._pad * 2 + d * 2 + self._gap
        h = self._pad * 2 + d
        super().__init__(
            master,
            width=w,
            height=h,
            highlightthickness=0,
            bd=0,
            bg=pick(self._bg_token),
            cursor="arrow",
            **kw,
        )

        self._centers = {
            "close": (self._pad + self._r, self._pad + self._r),
            "min": (self._pad + d + self._gap + self._r, self._pad + self._r),
        }
        self._cur_color = {k: v["base"] for k, v in self._DOTS.items()}
        self._hover_target: str | None = None
        self._group_hovered = False
        self._pressed: str | None = None

        self._ovals: dict[str, int] = {}
        self._glyphs: dict[str, list[int]] = {"close": [], "min": []}
        self._draw_items()

        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Destroy>", self._on_tl_destroy, add="+")
        app.on_theme_change(self._on_theme)

    def _draw_items(self) -> None:
        """Draw the two dots and their hidden hover glyphs onto the canvas."""
        r = self._r
        g = max(_TL_GLYPH_MIN, r * _TL_GLYPH_SCALE)
        lw = max(_TL_LINE_MIN, r * _TL_LINE_SCALE)
        for key, spec in self._DOTS.items():
            cx, cy = self._centers[key]
            oval = self.create_oval(
                cx - r, cy - r, cx + r, cy + r,
                fill=spec["base"],
                outline=spec["ring"],
                width=1,
            )
            self._ovals[key] = oval
            if key == "close":
                l1 = self.create_line(
                    cx - g, cy - g, cx + g, cy + g,
                    fill=spec["glyph"], width=lw, capstyle="round", state="hidden",
                )
                l2 = self.create_line(
                    cx + g, cy - g, cx - g, cy + g,
                    fill=spec["glyph"], width=lw, capstyle="round", state="hidden",
                )
                self._glyphs[key] = [l1, l2]
            else:
                l1 = self.create_line(
                    cx - g * 1.15, cy, cx + g * 1.15, cy,
                    fill=spec["glyph"], width=lw, capstyle="round", state="hidden",
                )
                self._glyphs[key] = [l1]

    def _on_tl_destroy(self, ev=None) -> None:
        """Cancel this widget's dot animations when it is destroyed."""
        _cancel_anims_on_destroy(self, ev)

    def _on_theme(self) -> None:
        """Repaint the canvas background to match a theme change."""
        if not self.winfo_exists():
            return
        try:
            self.configure(bg=pick(self._bg_token))
        except tk.TclError:
            pass

    def _hit_test(self, x: float, y: float) -> str | None:
        """Return the dot key under `(x, y)`, or None when the pointer misses both dots."""
        hit_r2 = (self._r + _TL_HIT_SLACK) ** 2
        for key, (cx, cy) in self._centers.items():
            if (x - cx) ** 2 + (y - cy) ** 2 <= hit_r2:
                return key
        return None

    def _set_glyphs_visible(self, visible: bool) -> None:
        """Show or hide every dot's hover glyph."""
        st = "normal" if visible else "hidden"
        for items in self._glyphs.values():
            for item_id in items:
                self.itemconfigure(item_id, state=st)

    def _fade_dot(self, key: str, target_hex: str, duration_ms: int = _DUR_DOT_DEFAULT) -> None:
        """Tween one dot's fill colour toward `target_hex`."""
        start_hex = self._cur_color[key]
        if start_hex.upper() == target_hex.upper():
            return

        def apply_c(c: str):
            self._cur_color[key] = c
            self.itemconfigure(self._ovals[key], fill=c)

        animate_color(self, f"dot_{key}", start_hex, target_hex, apply_c, duration_ms=duration_ms)

    def _on_motion(self, ev) -> None:
        """Reveal glyphs and fade dots to match the hovered/pressed dot under the pointer."""
        hit = self._hit_test(ev.x, ev.y)
        if not self._group_hovered:
            self._group_hovered = True
            self._set_glyphs_visible(True)
        if hit != self._hover_target:
            self._hover_target = hit
            self.configure(cursor="hand2" if hit else "arrow")
            for key, spec in self._DOTS.items():
                if self._pressed == key:
                    tgt = spec["press"]
                elif hit == key:
                    tgt = spec["hover"]
                else:
                    tgt = spec["base"]
                self._fade_dot(key, tgt, duration_ms=_DUR_DOT_HOVER)

    def _on_leave(self, _ev=None) -> None:
        """Hide glyphs and fade every dot back to its resting colour."""
        self._group_hovered = False
        self._hover_target = None
        self._pressed = None
        self.configure(cursor="arrow")
        self._set_glyphs_visible(False)
        for key, spec in self._DOTS.items():
            self._fade_dot(key, spec["base"], duration_ms=_DUR_DOT_LEAVE)

    def _on_press(self, ev):
        """Darken the pressed dot and swallow the event."""
        hit = self._hit_test(ev.x, ev.y)
        self._pressed = hit
        if hit is not None:
            self._fade_dot(hit, self._DOTS[hit]["press"], duration_ms=_DUR_DOT_PRESS)
            return "break"
        return None

    def _on_release(self, ev):
        """Restore the pressed dot colour and fire the close/minimize action on a matching release."""
        pressed = self._pressed
        self._pressed = None
        if pressed is None:
            return None
        hit = self._hit_test(ev.x, ev.y)
        spec = self._DOTS[pressed]
        self._fade_dot(pressed, spec["hover"] if hit == pressed else spec["base"], duration_ms=_DUR_DOT_RELEASE)
        if hit == pressed:
            if pressed == "close":
                cb = self._on_close or self.app.on_close_request
                self.after_idle(cb)
            elif pressed == "min":
                cb = self._on_minimize or self.app.minimize_window
                self.after_idle(cb)
        return "break"

# ── Dynamic-Island notifications ──


class Toast(ctk.CTkFrame):
    """Top-center iOS Dynamic Island feedback capsule with 60fps slide & color cross-fade."""

    _SUCCESS_KEYWORDS = ("解锁", "登录", "保存", "创建", "修改", "更新", "存入", "导入", "导出", "上传", "恢复", "同步")
    _STYLES = {
        "error": (("#DC2626", "#B91C1C"), ("#F87171", "#EF4444"), "#FEE2E2"),
        "green": (("#16A34A", "#15803D"), ("#4ADE80", "#22C55E"), "#DCFCE7"),
        "default": (("#111827", "#0B0F19"), ("#374151", "#334155"), "#94A3B8"),
    }

    def __init__(self, master):
        super().__init__(
            master,
            corner_radius=19,
            bg_color=win32.GLASS_COLORKEY_HEX,
            fg_color=("#111827", "#0B0F19"),
            border_width=1,
            border_color=("#374151", "#334155"),
        )
        self._dot = ctk.CTkFrame(self, width=8, height=8, corner_radius=4, fg_color="#94A3B8")
        self._dot.pack(side="left", padx=(14, 0), pady=9)
        self._label = ctk.CTkLabel(self, text="", font=f(12, "bold"), text_color="#FFFFFF")
        self._label.pack(side="left", padx=(9, 16), pady=8)
        self._job = None
        self._cur_y = _TOAST_HIDDEN_Y
        self._cur_fg = resolve_color(("#111827", "#0B0F19"))
        self._cur_border = resolve_color(("#374151", "#334155"))
        self._cur_dot = "#94A3B8"
        self._apply_glass()
        self.bind("<Map>", lambda _e: self._apply_glass(), add="+")

    def _apply_glass(self) -> None:
        """Enable the child-glass layer for this capsule."""
        _apply_child_glass(self)

    def _resolve_style(self, msg: str, kind: str) -> tuple:
        """Resolve the (fg, border, dot) style tuple for a message and toast kind."""
        if kind == "error":
            return self._STYLES["error"]
        if kind in ("login_success", "save_success"):
            return self._STYLES["green"]
        if kind == "success" and any(kw in msg for kw in self._SUCCESS_KEYWORDS):
            return self._STYLES["green"]
        return self._STYLES["default"]

    def _apply_toast_colors(self, fg, border, dot) -> None:
        """Apply the resolved (fg, border, dot) colours immediately and cache their hex forms."""
        self._cur_fg = resolve_color(fg)
        self._cur_border = resolve_color(border)
        self._cur_dot = resolve_color(dot)
        self.configure(fg_color=fg, border_color=border, bg_color=win32.GLASS_COLORKEY_HEX)
        self._dot.configure(fg_color=dot)

    def _cross_fade_colors(self, fg, border, dot) -> None:
        """Cross-fade fg/border/dot from the current colours to the resolved target colours."""
        s_fg, e_fg = self._cur_fg, resolve_color(fg)
        s_bd, e_bd = self._cur_border, resolve_color(border)
        s_dt, e_dt = self._cur_dot, resolve_color(dot)

        def step_cross(p: float):
            self._cur_fg = lerp_color(s_fg, e_fg, p)
            self._cur_border = lerp_color(s_bd, e_bd, p)
            self._cur_dot = lerp_color(s_dt, e_dt, p)
            self.configure(fg_color=self._cur_fg, border_color=self._cur_border, bg_color=win32.GLASS_COLORKEY_HEX)
            self._dot.configure(fg_color=self._cur_dot)

        def done_cross():
            if self.winfo_exists():
                self._apply_toast_colors(fg, border, dot)

        animate(self, "toast_color", _DUR_TOAST_COLOR, step_cross, easing="cubic_out", on_done=done_cross)

    def _slide_to(self, start_y: float, end_y: float, duration_ms: int, easing: str, on_done=None, lift: bool = False) -> None:
        """Tween the vertical placement from `start_y` to `end_y`, optionally lifting above siblings."""
        def step(p: float):
            self._cur_y = lerp(start_y, end_y, p)
            self.place(relx=0.5, rely=0.0, y=round(self._cur_y), anchor="n")
            if lift:
                self.lift()

        animate(self, "toast_pos", duration_ms, step, easing=easing, on_done=on_done)

    def show(self, msg: str, kind: str = "info", ms: int = 2600) -> None:
        """Slide the capsule in and show `msg` with the style resolved from `kind`."""
        if self._job:
            self.after_cancel(self._job)
            self._job = None

        fg, border, dot = self._resolve_style(msg, kind)
        self._label.configure(text=msg)

        if self.winfo_ismapped():
            self._cross_fade_colors(fg, border, dot)
            start_y = self._cur_y
        else:
            self._apply_toast_colors(fg, border, dot)
            start_y = _TOAST_HIDDEN_Y
            self._apply_glass()

        self._slide_to(start_y, _TOAST_REST_Y, _DUR_TOAST_SLIDE_IN, "back_out", lift=True)
        self._job = self.after(ms, self.hide)

    def hide(self) -> None:
        """Slide the capsule back off-screen and forget its placement."""
        if self._job:
            self.after_cancel(self._job)
            self._job = None
        if not self.winfo_ismapped():
            self._cur_y = _TOAST_HIDDEN_Y
            self.place_forget()
            return
        start_y = self._cur_y

        def done_out():
            if self.winfo_exists():
                self._cur_y = _TOAST_HIDDEN_Y
                self.place_forget()

        self._slide_to(start_y, _TOAST_OUT_Y, _DUR_TOAST_OUT, "cubic_in_out", on_done=done_out)


class NoticeIsland(ctk.CTkFrame):
    """Top-right long Dynamic Island notification with close and 7-day mute actions."""

    def __init__(self, app):
        super().__init__(
            app,
            corner_radius=18,
            bg_color=win32.GLASS_COLORKEY_HEX,
            fg_color=("#111827", "#0B0F19"),
            border_width=1,
            border_color=("#F59E0B", "#D97706"),
        )
        self.app = app
        self._session_dismissed = False
        self._cur_y = _NOTICE_HIDDEN_Y
        self._apply_glass()
        self.bind("<Map>", lambda _e: self._apply_glass(), add="+")

        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(fill="both", expand=True, padx=14, pady=9)

        dot = ctk.CTkFrame(row, width=8, height=8, corner_radius=4, fg_color="#F59E0B")
        dot.pack(side="left", padx=(0, 8))

        self._build_text(row)
        self._build_actions(row)

    def _build_text(self, row) -> None:
        """Lay out the shield title and the AES-256-GCM sync disclaimer body."""
        txt_col = ctk.CTkFrame(row, fg_color="transparent")
        txt_col.pack(side="left", fill="x")
        ctk.CTkLabel(
            txt_col,
            text="🛡 安全同步声明",
            font=f(12, "bold"),
            text_color="#FBBF24",
            anchor="w",
            height=16,
        ).pack(anchor="w")
        ctk.CTkLabel(
            txt_col,
            text="不建议明文存放于网盘中；即使是自建存储，本软件也强制仅以 AES-256-GCM 密文格式 (.spv) 上传与同步。",
            font=f(11),
            text_color="#E5E7EB",
            anchor="w",
            justify="left",
            wraplength=310,
        ).pack(anchor="w", pady=(2, 0))

    def _build_actions(self, row) -> None:
        """Lay out the 'mute 7 days' and close buttons for the notice capsule."""
        acts = ctk.CTkFrame(row, fg_color="transparent")
        acts.pack(side="left", padx=(12, 0))
        AnimatedButton(
            acts,
            text="7日内不再显示",
            width=96,
            height=26,
            corner_radius=13,
            font=f(11),
            fg_color="#1F2937",
            hover_color="#374151",
            text_color="#F3F4F6",
            command=self.mute_7_days,
        ).pack(side="left")
        AnimatedButton(
            acts,
            text="✕",
            width=26,
            height=26,
            corner_radius=13,
            font=f(11, "bold"),
            fg_color="#1F2937",
            hover_color="#374151",
            text_color="#D1D5DB",
            command=self.dismiss,
        ).pack(side="left", padx=(6, 0))

    def _apply_glass(self) -> None:
        """Enable the child-glass layer for this capsule."""
        _apply_child_glass(self)

    def should_show_sync_notice(self) -> bool:
        """Return True when the notice may show (not dismissed this session and past any mute window)."""
        if self._session_dismissed:
            return False
        mute_until = int(getattr(self.app.settings, "sync_notice_mute_until", 0) or 0)
        return int(time.time()) >= mute_until

    def show_sync_notice(self) -> None:
        """Slide the notice in from the top-right when it should be shown."""
        if not self.should_show_sync_notice():
            return
        start_y = self._cur_y if self.winfo_ismapped() else _NOTICE_HIDDEN_Y
        self._apply_glass()

        def step_in(p: float):
            self._cur_y = lerp(start_y, _NOTICE_REST_Y, p)
            self.place(relx=1.0, rely=0.0, x=-_NOTICE_RIGHT_INSET, y=round(self._cur_y), anchor="ne")
            self.lift()

        animate(self, "notice_pos", _DUR_NOTICE_IN, step_in, easing="cubic_out")

    def dismiss(self) -> None:
        """Dismiss the notice for the current session and hide it."""
        self._session_dismissed = True
        self.hide()

    def mute_7_days(self) -> None:
        """Mute the sync notice for seven days, persist the choice, and hide the capsule."""
        self._session_dismissed = True
        self.app.settings.sync_notice_mute_until = int(time.time()) + _NOTICE_MUTE_SECONDS
        self.app.settings.save()
        self.hide()

    def hide(self) -> None:
        """Slide the notice back off the top-right and forget its placement."""
        if not self.winfo_ismapped():
            self._cur_y = _NOTICE_HIDDEN_Y
            self.place_forget()
            return
        start_y = self._cur_y

        def step_out(p: float):
            self._cur_y = lerp(start_y, _NOTICE_OUT_Y, p)
            self.place(relx=1.0, rely=0.0, x=-_NOTICE_RIGHT_INSET, y=round(self._cur_y), anchor="ne")

        def done_out():
            if self.winfo_exists():
                self._cur_y = _NOTICE_HIDDEN_Y
                self.place_forget()

        animate(self, "notice_pos", _DUR_NOTICE_OUT, step_out, easing="cubic_in_out", on_done=done_out)

# ── Strength meter & password inputs ──


class StrengthMeter(ctk.CTkFrame):
    """Animated password-strength bar with a label, entropy readout and optional tips line."""

    def __init__(self, master, compact: bool = False):
        super().__init__(master, fg_color="transparent")
        self.compact = compact
        self._cur_val = 0.0
        self._cur_color = _METER_IDLE_COLOR
        self.bar = ctk.CTkProgressBar(self, height=6, corner_radius=3, fg_color=C["card2"],
                                      progress_color=_METER_IDLE_COLOR)
        self.bar.pack(fill="x")
        self.bar.set(0)
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(fill="x", pady=(6, 0))
        self.lbl = label(row, "强度：—", 12, weight="bold")
        self.lbl.pack(side="left")
        self.info = label(row, "", 11, "text3")
        self.info.pack(side="right")
        self.tips = None
        if not compact:
            self.tips = label(self, "", 11, "text3", anchor="w", justify="left")
            self.tips.pack(fill="x", pady=(2, 0))

    def set(self, password: str):
        """Evaluate `password` and animate the bar/labels to reflect its strength."""
        s = evaluate(password)
        start_val = self._cur_val
        target_val = s.score / 100.0
        start_col = self._cur_color
        target_col = s.color

        def step(p: float):
            self._cur_val = lerp(start_val, target_val, p)
            self._cur_color = lerp_color(start_col, target_col, p)
            self.bar.set(self._cur_val)
            self.bar.configure(progress_color=self._cur_color)

        animate(self, "meter", _DUR_METER, step, easing="cubic_out")
        self.lbl.configure(text=f"强度：{s.label}", text_color=s.color if s.level >= 0 else C["text2"])
        self.info.configure(text=f"{s.entropy:.0f} bits · 破解约需 {s.crack_time}" if password else "")
        if self.tips is not None:
            self.tips.configure(text=("💡 " + "；".join(s.tips[:2])) if s.tips else "")
        return s


class PasswordField(_ImeLockMixin, ctk.CTkFrame):
    """Entry with show/hide toggle, optional change callback and automatic English-only IME lock."""

    def __init__(self, master, placeholder="", on_change=None, height=38, font=None, masked=True, width=200,
                 disable_ime: bool = True):
        super().__init__(master, fg_color="transparent")
        self.var = ctk.StringVar()
        self._masked = masked
        self._disable_ime = disable_ime
        self.entry = entry(self, placeholder, show="•" if masked else "", height=height,
                           font=font or mono(14), textvariable=self.var, width=width)
        self.entry.pack(side="left", fill="x", expand=True)
        self.eye = AnimatedButton(self, text="👁" if masked else "🙈", width=height, height=height, corner_radius=8,
                                  font=("Segoe UI Emoji", 13), command=self.toggle, **BTN_STYLES["secondary"])
        self.eye.pack(side="left", padx=(6, 0))
        if on_change:
            self.var.trace_add("write", lambda *_: on_change(self.var.get()))
        self._ime_in_job = None
        self._ime_out_job = None
        if disable_ime:
            self._bind_ime_lifecycle(self.entry._entry)

    def _on_focus_in(self, _ev=None) -> None:
        """Disable the IME and re-assert the lock shortly after focus settles."""
        if not self.winfo_exists():
            return
        self._lock_ime_and_reschedule(self.entry._entry)

    def _on_focus_out(self, _ev=None) -> None:
        """Schedule an IME restore once focus settles outside the entry."""
        if not self.winfo_exists():
            return
        self._schedule_ime_restore()

    def toggle(self):
        """Toggle the mask between hidden bullets and plaintext."""
        self._masked = not self._masked
        self.entry.configure(show="•" if self._masked else "")
        self.eye.configure(text="👁" if self._masked else "🙈")

    def shake(self) -> None:
        """Pulse the entry border and jitter the field horizontally for wrong-password feedback."""
        self.entry.pulse_border(C["danger"], duration_ms=_DUR_SHAKE_PULSE)

        def step(p: float):
            dx = round(_SHAKE_AMPLITUDE * math.sin(p * math.pi * _SHAKE_CYCLES) * (1.0 - p))
            self.entry.pack_configure(padx=(max(0, dx), max(0, -dx)))

        animate(self, "shake", _DUR_SHAKE, step, easing="linear",
                on_done=lambda: self.winfo_exists() and self.entry.pack_configure(padx=0))

    def get(self) -> str:
        """Return the current entry text."""
        return self.var.get()

    def set(self, value: str):
        """Set the entry text to `value`."""
        self.var.set(value)

    def focus(self):
        """Move keyboard focus to the inner entry."""
        self.entry.focus_set()

class ObfuscatedPasswordEntry(_ImeLockMixin, ctk.CTkFrame):
    """Centered password entry with no reveal toggle, English-only IME lock, and probabilistic masking.

    Never shows a blinking text insertion caret (`insertwidth=0, insertontime=0`) and blocks caret
    positioning on the placeholder text. When `underline=True`, renders an animated dynamic horizontal
    line below the text to indicate the active input position.
    """

    _ALLOWED_PASSTHROUGH = {"Tab", "ISO_Left_Tab", "Shift_L", "Shift_R", "Control_L",
                            "Control_R", "Alt_L", "Alt_R", "Escape"}
    _BLOCKED_NAV_KEYS = {"Left", "Right", "Up", "Down", "Home", "End", "Prior", "Next", "Insert"}

    def __init__(self, master, placeholder: str = "请输入主密码", width: int = 330,
                 height: int = 42, on_submit=None, underline: bool = False):
        super().__init__(master, fg_color="transparent")
        self.buf = ObfuscatedBuffer()
        self._placeholder = placeholder
        self._on_submit = on_submit
        self._disabled = False
        self._selected_all = False
        self._showing_ph = True
        self._underline = underline
        self._focused = False
        self._rule: tk.Canvas | None = None
        self._rule_canvas: tk.Canvas | None = None
        self._cur_rule = resolve_color(C["border"])

        self._var = ctk.StringVar(value=placeholder)
        self._build_entry(width, height)
        self._wire_entry()

    def _build_entry(self, width: int, height: int) -> None:
        """Create the centred entry, plus the animated underline rule when `underline` is set."""
        if self._underline:
            self.entry = ctk.CTkEntry(
                self,
                placeholder_text="",
                width=width,
                height=height,
                corner_radius=0,
                border_width=0,
                fg_color=C["card"],
                text_color=C["text3"],
                font=f(13),
                justify="center",
                textvariable=self._var,
            )
            self.entry.pack(fill="x", expand=True, padx=4, pady=(0, 2))
            rc = tk.Canvas(
                self,
                width=width,
                height=4,
                highlightthickness=0,
                bd=0,
                bg=pick(C["card"]),
            )
            rc.pack(fill="x", padx=2)
            rc.bind("<Configure>", lambda _e: self._draw_rule(), add="+")
            self._rule_canvas = rc
            self._rule = rc
        else:
            self.entry = entry(self, placeholder="", width=width, height=height, font=f(12),
                               justify="center", textvariable=self._var, text_color=C["text3"])
            self.entry.pack(fill="x", expand=True)

    def _wire_entry(self) -> None:
        """Suppress the caret, bind input/IME handlers and set up the underline rule."""
        self._ime_in_job = None
        self._ime_out_job = None
        inner = self.entry._entry
        inner._spg_no_ime = True
        self._suppress_caret()
        inner.bind("<ButtonPress-1>", self._on_mouse_click)
        inner.bind("<B1-Motion>", lambda _e: "break")
        inner.bind("<ButtonRelease-1>", lambda _e: "break")
        inner.bind("<Double-Button-1>", lambda _e: "break")
        inner.bind("<Triple-Button-1>", lambda _e: "break")
        inner.bind("<KeyPress>", self._on_key)
        inner.bind("<<Paste>>", self._on_paste)
        inner.bind("<<Copy>>", lambda _e: "break")
        inner.bind("<<Cut>>", lambda _e: "break")
        inner.bind("<Button-3>", lambda _e: "break")
        self._bind_ime_lifecycle(inner)
        if self._rule_canvas is not None:
            self._rule_canvas.bind("<ButtonPress-1>", self._on_mouse_click)
            self._draw_rule()

    def _suppress_caret(self) -> None:
        """Completely hide the blinking Tk entry insertion cursor."""
        try:
            inner = self.entry._entry
            inner.configure(
                insertwidth=0,
                insertontime=0,
                insertofftime=1000000,
                exportselection=0,
                cursor="hand2",
            )
            self.entry.configure(cursor="hand2")
        except Exception:
            pass

    def _on_mouse_click(self, _ev=None):
        """Focus input on click without placing a blinking caret or selecting placeholder text."""
        if self._disabled:
            return "break"
        self._suppress_caret()
        inner = self.entry._entry
        try:
            inner.focus_set()
            inner.selection_clear()
        except Exception:
            pass
        self._selected_all = False
        return "break"

    def _draw_rule(self) -> None:
        """Repaint the subtle light-gray underline beneath the placeholder/entry text."""
        rc = self._rule_canvas
        if rc is None or not rc.winfo_exists():
            return
        try:
            rc.configure(bg=pick(C["card"]))
        except tk.TclError:
            return
        w = max(1, rc.winfo_width())
        if w <= 4:
            w = max(120, int(rc.cget("width") or 330))
        h = max(3, rc.winfo_height())
        cy = h / 2.0
        rc.delete("all")
        # Static subtle light-gray horizontal underline under "请输入主密码"
        track_col = resolve_color(C["border"])
        rc.create_line(2, cy, w - 2, cy, fill=track_col, width=2, capstyle="round")

    def _set_appearance_mode(self, mode_string):
        """Re-seed the underline colour and redraw it after an appearance-mode change."""
        cancel_anim(self, "rule_fg")
        super()._set_appearance_mode(mode_string)
        self._suppress_caret()
        self._cur_rule = resolve_color(C["border"])
        self._draw_rule()

    def _sync_display(self):
        """Refresh the visible mask or placeholder text to match the obfuscated buffer."""
        self._selected_all = False
        self._suppress_caret()
        inner = self.entry._entry
        if self.buf.text:
            self._showing_ph = False
            self.entry.configure(text_color=C["text"], font=mono(17 if self._underline else 16))
            self._var.set(self.buf.display_mask())
            inner.selection_clear()
        else:
            self._showing_ph = True
            self.entry.configure(text_color=C["text3"], font=f(13 if self._underline else 12))
            self._var.set(self._placeholder)
            inner.selection_clear()

    def _on_key(self, ev):
        """Route one key press; return 'break' to swallow it or None to let Tk handle it."""
        if ev.keysym in self._ALLOWED_PASSTHROUGH:
            return None
        if ev.keysym in self._BLOCKED_NAV_KEYS:
            return "break"
        if ev.keysym in ("Return", "KP_Enter"):
            if not self._disabled and self._on_submit:
                self._on_submit()
            return "break"
        if self._disabled:
            return "break"

        ctrl = bool(ev.state & _CTRL_MASK)
        alt = bool(ev.state & _ALTGR_MASK) or bool(ev.state & _ALT_MASK)
        if ctrl and not alt:
            return self._on_ctrl_combo(ev.keysym.lower())
        if alt:
            return None
        return self._on_edit_key(ev)

    def _on_ctrl_combo(self, k: str):
        """Handle a Ctrl (without Alt) combination, returning the event disposition."""
        if k == "v":
            return self._on_paste()
        if k in ("c", "x"):
            return "break"
        if k == "a":
            if self.buf.text:
                self._selected_all = True
            return "break"
        return None

    def _on_edit_key(self, ev):
        """Apply an editing key (BackSpace/Delete/insertable char) to the obfuscated buffer."""
        if ev.keysym == "BackSpace":
            if self._selected_all:
                self.buf.clear()
            else:
                self.buf.backspace()
            self._sync_display()
            return "break"
        if ev.keysym == "Delete":
            self.buf.clear()
            self._sync_display()
            return "break"

        if ev.char and len(ev.char) == 1 and ord(ev.char) >= _PRINTABLE_MIN and ord(ev.char) != _DELETE_CHAR:
            if self._selected_all:
                self.buf.clear()
            self.buf.append(ev.char)
            self._sync_display()
        return "break"

    def _on_paste(self, _ev=None):
        """Append clipboard text (ignoring newlines) to the obfuscated buffer."""
        if self._disabled:
            return "break"
        try:
            text = self.clipboard_get()
        except Exception:
            text = ""
        if text:
            if self._selected_all:
                self.buf.clear()
            self.buf.extend(text)
            self._sync_display()
        return "break"

    def _on_focus_in(self, _ev=None) -> None:
        """Suppress the caret, lock the IME and clear any selection on focus."""
        if not self.winfo_exists():
            return
        self._focused = True
        self._suppress_caret()
        self._lock_ime_and_reschedule(self.entry._entry)
        self.entry._entry.selection_clear()

    def _on_focus_out(self, _ev=None) -> None:
        """Clear focus state and schedule an IME restore once focus leaves."""
        if not self.winfo_exists():
            return
        self._focused = False
        self._schedule_ime_restore()

    def shake(self) -> None:
        """Pulse the border (when not underlined) and jitter the entry for wrong-password feedback."""
        if not self._underline and hasattr(self.entry, "pulse_border"):
            self.entry.pulse_border(C["danger"], duration_ms=_DUR_SHAKE_PULSE_LARGE)

        base_pad = 4 if self._underline else 0

        def step(p: float):
            dx = round(_SHAKE_AMPLITUDE_LARGE * math.sin(p * math.pi * _SHAKE_CYCLES) * (1.0 - p))
            self.entry.pack_configure(padx=(max(0, base_pad + dx), max(0, base_pad - dx)))

        animate(self, "shake", _DUR_SHAKE, step, easing="linear",
                on_done=lambda: self.winfo_exists() and self.entry.pack_configure(padx=base_pad))

    def set_disabled(self, disabled: bool) -> None:
        """Enable or disable the entry while keeping the caret suppressed."""
        self._disabled = disabled
        self.entry.configure(state="disabled" if disabled else "normal")
        self._suppress_caret()

    def get(self) -> str:
        """Return the real (unmasked) typed password."""
        return self.buf.text

    def set(self, value: str) -> None:
        """Replace the buffer contents with `value` and refresh the display."""
        self.buf.clear()
        if value:
            self.buf.extend(value)
        self._sync_display()

    def clear(self) -> None:
        """Clear the buffer and refresh the display back to the placeholder."""
        self.buf.clear()
        self._sync_display()

    def focus(self) -> None:
        """Move keyboard focus to the inner entry while keeping the caret suppressed."""
        self._suppress_caret()
        self.entry.focus_set()
