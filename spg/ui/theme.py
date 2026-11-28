"""Design tokens (light, dark) and ttk styling."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

import customtkinter as ctk

FONT = "Microsoft YaHei UI"
MONO = "Consolas"

C = {
    "bg": ("#F1F5F9", "#0B0F17"),
    "sidebar": ("#FFFFFF", "#0F141F"),
    "card": ("#FFFFFF", "#131A27"),
    "card2": ("#F1F5F9", "#1B2436"),
    "input": ("#F8FAFC", "#0D131E"),
    "border": ("#E2E8F0", "#253147"),
    "text": ("#0F172A", "#F3F6FC"),
    "text2": ("#334155", "#B8C5D8"),
    "text3": ("#64748B", "#8A9BB3"),
    "hover": ("#EBF1F7", "#1D283B"),
    "nav_active": ("#E0F2FE", "#16293D"),
    "primary": ("#0284C7", "#0EA5E9"),
    "primary_h": ("#0369A1", "#0284C7"),
    "success": ("#16A34A", "#22C55E"),
    "warning": ("#D97706", "#F59E0B"),
    "danger": ("#DC2626", "#EF4444"),
    "danger_h": ("#B91C1C", "#DC2626"),
    "danger_soft": ("#FDECEC", "#3A1C2A"),
}

_ON_PRIMARY_FG = "#FFFFFF"
_MENU_FONT_SIZE = 10
_TREEVIEW_ROW_HEIGHT = 34
_TREEVIEW_FONT_SIZE = 10
_TREEVIEW_HEADING_PAD_X = 8
_TREEVIEW_HEADING_PAD_Y = 6


def _font(family: str, size: int, weight: str) -> tuple[str, int] | tuple[str, int, str]:
    """Build a font tuple; the weight slot is omitted for the default "normal" weight."""
    return (family, size, weight) if weight != "normal" else (family, size)


def f(size: int = 12, weight: str = "normal") -> tuple[str, int] | tuple[str, int, str]:
    """Return a UI font tuple at `size` and `weight`."""
    return _font(FONT, size, weight)


def mono(size: int = 14, weight: str = "normal") -> tuple[str, int] | tuple[str, int, str]:
    """Return a monospace font tuple at `size` and `weight`."""
    return _font(MONO, size, weight)


def is_dark() -> bool:
    """Return True when the current customtkinter appearance mode is Dark."""
    return ctk.get_appearance_mode() == "Dark"


_MORPH_T: float | None = None            # None = normal; 0.0 = Light .. 1.0 = Dark
_MORPH_COLORKEY_DARK: bool | None = None
_MORPH_INSTALLED = False
_GLASS_KEY_TUPLE = ("#FAFBFD", "#010203")


def blend_hex(c1: str, c2: str, t: float) -> str:
    """Fast RGB linear interpolation between two #RRGGBB hex strings."""
    s1 = c1.lstrip("#")
    s2 = c2.lstrip("#")
    if len(s1) != 6 or len(s2) != 6:
        return c2 if t >= 0.5 else c1
    tc = 0.0 if t <= 0.0 else (1.0 if t >= 1.0 else t)
    r = round(int(s1[0:2], 16) + (int(s2[0:2], 16) - int(s1[0:2], 16)) * tc)
    g = round(int(s1[2:4], 16) + (int(s2[2:4], 16) - int(s1[2:4], 16)) * tc)
    b = round(int(s1[4:6], 16) + (int(s2[4:6], 16) - int(s1[4:6], 16)) * tc)
    return f"#{r:02X}{g:02X}{b:02X}"


def set_theme_morph(t: float | None, colorkey_dark: bool | None = None) -> None:
    """Set global in-place theme color morph progress (0.0=Light .. 1.0=Dark, None=off)."""
    global _MORPH_T, _MORPH_COLORKEY_DARK
    _MORPH_T = None if t is None else max(0.0, min(1.0, float(t)))
    _MORPH_COLORKEY_DARK = colorkey_dark


def get_theme_morph() -> float | None:
    """Return the active theme morph progress, or None when morphing is off."""
    return _MORPH_T


def _is_glass_colorkey_pair(color: object) -> bool:
    """Return True when `color` is the glass colorkey (light, dark) pair."""
    if isinstance(color, (tuple, list)) and len(color) == 2:
        a, b = str(color[0]).upper(), str(color[1]).upper()
        return (a, b) == _GLASS_KEY_TUPLE
    return False


def _morph_pair(color: tuple[str, str] | list[str], t: float) -> str | None:
    """Resolve a (light, dark) pair at morph progress `t`, or None when it is not a color pair."""
    if _is_glass_colorkey_pair(color):
        use_dark = _MORPH_COLORKEY_DARK if _MORPH_COLORKEY_DARK is not None else is_dark()
        return color[1] if use_dark else color[0]
    c0, c1 = color[0], color[1]
    if isinstance(c0, str) and isinstance(c1, str) and c0.startswith("#") and c1.startswith("#"):
        return blend_hex(c0, c1, t)
    return None


def install_ctk_color_morph() -> None:
    """Hook CTkAppearanceModeBaseClass._apply_appearance_mode for zero-teardown smooth color morphing."""
    global _MORPH_INSTALLED
    if _MORPH_INSTALLED:
        return
    try:
        from customtkinter.windows.widgets.appearance_mode import CTkAppearanceModeBaseClass
        orig = CTkAppearanceModeBaseClass._apply_appearance_mode

        def _morphed_apply(self, color):
            mt = _MORPH_T
            if mt is not None and isinstance(color, (tuple, list)) and len(color) == 2:
                morphed = _morph_pair(color, mt)
                if morphed is not None:
                    return morphed
            return orig(self, color)

        CTkAppearanceModeBaseClass._apply_appearance_mode = _morphed_apply
        _MORPH_INSTALLED = True
    except Exception:
        pass


def pick(color: str | tuple[str, str] | list[str]) -> str:
    """Resolve a design token to a concrete color, blending light/dark during a theme morph."""
    if isinstance(color, (tuple, list)):
        if len(color) == 2 and _MORPH_T is not None:
            morphed = _morph_pair(color, _MORPH_T)
            if morphed is not None:
                return morphed
        return color[1] if is_dark() else color[0]
    return color


def scaling(widget: tk.Misc) -> float:
    """Return the window scaling factor for `widget`, defaulting to 1.0 when unavailable."""
    try:
        return ctk.ScalingTracker.get_window_scaling(widget.winfo_toplevel())
    except Exception:
        return 1.0


def style_ttk(root: tk.Misc) -> None:
    """Style ttk.Treeview to match the current CTk appearance."""
    s = ttk.Style(root)
    try:
        s.theme_use("clam")
    except Exception:
        pass
    sc = scaling(root)
    bg, fg, head = pick(C["card"]), pick(C["text"]), pick(C["card2"])
    s.configure("Vault.Treeview", background=bg, fieldbackground=bg, foreground=fg, borderwidth=0,
                rowheight=int(_TREEVIEW_ROW_HEIGHT * sc), font=(FONT, _TREEVIEW_FONT_SIZE), relief="flat")
    s.configure("Vault.Treeview.Heading", background=head, foreground=pick(C["text2"]), relief="flat",
                borderwidth=0, font=(FONT, _TREEVIEW_FONT_SIZE, "bold"),
                padding=(int(_TREEVIEW_HEADING_PAD_X * sc), int(_TREEVIEW_HEADING_PAD_Y * sc)))
    s.map("Vault.Treeview", background=[("selected", pick(C["primary"]))],
          foreground=[("selected", _ON_PRIMARY_FG)])
    s.map("Vault.Treeview.Heading", background=[("active", pick(C["hover"]))])
    s.layout("Vault.Treeview", [("Vault.Treeview.treearea", {"sticky": "nswe"})])


def menu_colors() -> dict[str, str | int | tuple[str, int]]:
    """Return tk.Menu styling kwargs derived from the current theme."""
    return dict(bg=pick(C["card"]), fg=pick(C["text"]), activebackground=pick(C["primary"]),
                activeforeground=_ON_PRIMARY_FG, bd=0, relief="flat",
                font=(FONT, _MENU_FONT_SIZE), tearoff=0)
