"""Application pages (wallpaper-backed floating canvas with asymmetric glass header).

`Page` is the shared base for every navigation page: it wires the drag guard, keeps the
glass-header bookkeeping attributes and builds the asymmetric header card (plus the optional
action pill). Its public surface — ``Page(master, app)``, ``setup_header`` and the lifecycle
hooks ``animate_page_in`` / ``on_page_enter`` / ``on_show`` / ``on_vault_changed`` /
``focus_default`` / ``on_shortcut`` — is what ``shell`` and ``app`` rely on, so it is stable.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import customtkinter as ctk

from ..backdrop import WallpaperCanvas
from ..theme import C, scaling
from ..widgets import label

if TYPE_CHECKING:  # pragma: no cover - typing only, avoids the runtime app/pages import cycle
    from ..app import App

# ── Header geometry (logical pixels, scaled by the window scaling factor) ──
HEADER_ROW_MIN_H = 80          # reserved height of the header grid row
HEADER_CARD_X = 24             # header card inset from the left edge
HEADER_CARD_Y = 12             # header card inset from the top edge
HEADER_PAD_X = 12              # inner horizontal padding of the header card
HEADER_PAD_Y = (6, 7)          # inner vertical padding of the header card
HEADER_RADIUS = 10             # corner radius shared by header card and action pill
ACTION_PILL_X = -24            # action pill inset from the right edge (negative relx offset)
ACTION_PILL_Y = 14             # action pill inset from the top edge
ACTION_PILL_PAD_X = 5          # inner horizontal padding of the action pill
ACTION_PILL_PAD_Y = 4          # inner vertical padding of the action pill

# ── Header text metrics ──
TITLE_SIZE = 15
TITLE_HEIGHT = 20
SUBTITLE_SIZE = 10
SUBTITLE_HEIGHT = 15

# Light/dark border colour shared by the header card and the action pill.
GLASS_BORDER_COLOR = ("#CBD5E1", "#334460")

# ── Drag guard ──
DRAG_GUARD_Y = 76              # only header-area drags move the frameless window
DRAG_GUARD_FALLBACK_Y = 999    # y used when an event carries no coordinates (never draggable)


class Page(WallpaperCanvas):
    """Wallpaper-backed page canvas with the shared asymmetric glass header."""

    def __init__(self, master, app: App):
        super().__init__(master, app)
        self.pack_propagate(False)
        self.grid_propagate(False)
        self._action_bar: ctk.CTkFrame | None = None
        self._action_pill: ctk.CTkFrame | None = None
        self._title_card: ctk.CTkFrame | None = None
        self.app.bind_drag(self, guard=lambda e: getattr(e, "y", DRAG_GUARD_FALLBACK_Y) < DRAG_GUARD_Y)

    def _glass_card(self, master) -> ctk.CTkFrame:
        """Create a glass card registered on the Win32 child-glass layer over the wallpaper."""
        bg_c = self.app.glass_bg_color() if hasattr(self.app, "glass_bg_color") else C["bg"]
        card = ctk.CTkFrame(
            master,
            fg_color=C["card"],
            bg_color=bg_c,
            corner_radius=HEADER_RADIUS,
            border_width=1,
            border_color=GLASS_BORDER_COLOR,
        )
        self.app.register_glass(card, page=self)
        return card

    def setup_header(self, title: str, subtitle: str = "", with_actions: bool = False) -> ctk.CTkFrame | None:
        """Build the header card (and action pill); returns the action bar, or None."""
        self.grid_rowconfigure(0, minsize=int(HEADER_ROW_MIN_H * scaling(self)))

        title_card = self._glass_card(self)
        title_card.place(x=HEADER_CARD_X, y=HEADER_CARD_Y, anchor="nw")
        tb = ctk.CTkFrame(title_card, fg_color="transparent")
        tb.pack(padx=HEADER_PAD_X, pady=HEADER_PAD_Y)
        t_lbl = label(tb, title, TITLE_SIZE, "text", weight="bold", height=TITLE_HEIGHT)
        t_lbl.pack(anchor="w")
        drag_targets = [title_card, tb, t_lbl]
        if subtitle:
            s_lbl = label(tb, subtitle, SUBTITLE_SIZE, "text2", height=SUBTITLE_HEIGHT)
            s_lbl.pack(anchor="w", pady=(1, 0))
            drag_targets.append(s_lbl)
        for w in drag_targets:
            self.app.bind_drag(w)
        self._title_card = title_card

        if with_actions:
            pill = self._glass_card(self)
            pill.place(relx=1.0, x=ACTION_PILL_X, y=ACTION_PILL_Y, anchor="ne")
            inner = ctk.CTkFrame(pill, fg_color="transparent")
            inner.pack(padx=ACTION_PILL_PAD_X, pady=ACTION_PILL_PAD_Y)
            self._action_pill = pill
            self._action_bar = inner
            return inner
        return None

    def animate_page_in(self) -> None:
        # Keep layered header cards stationary to avoid 60fps DWM child-window recomposition stutter
        self.on_page_enter()

    def on_page_enter(self) -> None:
        """Hook invoked when the page finishes its entrance animation (no-op by default)."""

    def on_show(self) -> None:
        """Hook invoked whenever the page becomes (or is re-)selected (no-op by default)."""

    def on_vault_changed(self) -> None:
        """Hook invoked after the vault is locked, unlocked or cleared (no-op by default)."""

    def focus_default(self) -> None:
        """Hook invoked to hand keyboard focus to the page's default widget (no-op by default)."""

    def on_shortcut(self, action: str) -> None:
        """Hook invoked for a keyboard shortcut forwarded by the shell (no-op by default)."""
