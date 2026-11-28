"""Unlocked UI: smart idle pre-warming, animated sidebar indicator & O(1) instant transitions."""

from __future__ import annotations

import time
import tkinter as tk
from typing import TYPE_CHECKING

import customtkinter as ctk
from PIL import Image

from .. import VERSION
from ..core import debug_log
from .animator import animate, animate_color, cancel_anim, cancel_subtree, lerp, resolve_color
from .backdrop import WallpaperCanvas
from .theme import C, f, pick, scaling
from .widgets import WindowTrafficLights, button, divider, label, render_aligned_icon

if TYPE_CHECKING:  # pragma: no cover - typing only, avoids the runtime pages import cycle
    from .pages import Page

SIDEBAR_W = 216
"""Requested sidebar width in logical pixels."""

NAV = [
    ("生成工具", [("generator", "🎲", "密码生成器"), ("entropy", "🖱", "轨迹熵生成"), ("ssh", "🔐", "SSH 密钥")]),
    ("密码管理", [("vault", "🗄", "密码库"), ("health", "🛡", "安全中心"), ("sync", "☁", "备份同步")]),
    ("系统", [("settings", "⚙", "设置"), ("about", "ℹ", "关于"), ("license", "📜", "代码许可")]),
]
NAV_ORDER = ("generator", "entropy", "ssh", "vault", "health", "sync", "settings", "about", "license")

DEFAULT_PAGE_KEY = "generator"

# ── Layout ──
SIDEBAR_MIN_REQ = 160          # a requestwidth below this means the sidebar is still collapsed
SIDEBAR_FALLBACK_W = 216       # floor for the scaled sidebar width
SIDEBAR_OFFSCREEN_PAD = 12     # extra px parked past the left edge while sliding in/out
SIDEBAR_CONTENT_GAP = 1        # 1px gap between sidebar separator and content host
MIN_SHELL_WIDTH = 260          # skip layout sync until the shell is at least this wide
HIDDEN_Y_THRESHOLD = 1000      # widgets at y >= this are treated as parked offscreen
OFFSCREEN_Y = 2000             # parking slot far below the viewport (anti-flicker)

# ── Sidebar widget metrics ──
LOGO_PX = 38
NAV_ICON_PX = 16
NAV_BTN_H = 37
NAV_BTN_RADIUS = 9
PILL_W = 4
PILL_H = 22
PILL_X = 6

# ── Animation timings (ms) ──
HOVER_CHECK_MS = 120
NAV_HOVER_MS = 110
NAV_LEAVE_MS = 125
NAV_SELECT_MS = 130
PILL_ANIM_MS = 150
ENTER_SIDEBAR_MS = 220
ENTER_PAGE_MS = 180
EXIT_SIDEBAR_MS = 220
SWITCH_OUT_MS = 130
SWITCH_IN_MS = 160
PREWARM_DELAY_MS = 500
PREWARM_RETRY_MS = 300
PREWARM_STEP_MS = 280

# ── Easing presets ──
EASE_OUT = "cubic_out"
EASE_IN = "cubic_in"
EASE_IN_OUT = "cubic_in_out"


def _page_class(key: str) -> type[Page]:
    """Return the Page subclass implementing navigation `key` (lazy import avoids a cycle)."""
    from .pages import about, entropy, generator, health, license, settings, ssh, sync, vault
    return {
        "generator": generator.GeneratorPage,
        "entropy": entropy.EntropyPage,
        "ssh": ssh.SshPage,
        "vault": vault.VaultPage,
        "health": health.HealthPage,
        "sync": sync.SyncPage,
        "settings": settings.SettingsPage,
        "license": license.LicensePage,
        "about": about.AboutPage,
    }[key]


class Shell(WallpaperCanvas):
    """Unlocked application frame: animated sidebar navigation plus the page content host."""

    def __init__(self, app) -> None:
        super().__init__(app, app)
        self.pack_propagate(False)
        self.grid_propagate(False)
        self.app = app
        self.pages: dict[str, Page] = {}
        self.buttons: dict[str, ctk.CTkButton] = {}
        self._btn_icons: dict[str, str] = {}
        self._btn_fg: dict[str, str] = {}
        self.current: str | None = None
        self._prewarm_job = None
        self._pill_y: float | None = None
        self._sb_px = max(SIDEBAR_FALLBACK_W, round(SIDEBAR_W * scaling(app)))
        self._sidebar_x = 0.0
        self._entering = False
        self._hovered_nav: str | None = None
        self._hover_check_job = None
        self._nav_seq = 0
        self._transitioning_out: tk.Misc | None = None

        self._build_content_host()
        self._build_sidebar_frame()
        self._build_branding()
        self._build_nav_buttons()
        self._build_footer()
        self._bind_shell_events()

    # ═══════════════════════════ Construction ═══════════════════════════
    def _build_content_host(self) -> None:
        """Create the right-hand frame hosting the active page over aligned wallpaper."""
        self.content = tk.Frame(self, bg=pick(C["bg"]), bd=0, highlightthickness=0)
        self.content.place(
            x=self._sb_px + SIDEBAR_CONTENT_GAP,
            y=0,
            width=max(1, self.app.winfo_width() - self._sb_px - SIDEBAR_CONTENT_GAP),
            relheight=1.0,
        )

    def _build_sidebar_frame(self) -> None:
        """Create the sidebar container and its 1px separator line."""
        sb = ctk.CTkFrame(self, width=SIDEBAR_W, fg_color=C["sidebar"], corner_radius=0, border_width=0)
        sb.pack_propagate(False)
        sb.place(x=0, y=0, relheight=1.0)
        self.sidebar = sb

        self._sep = ctk.CTkFrame(self, width=1, fg_color=C["border"], corner_radius=0)
        self._sep.place(x=self._sb_px, y=0, relheight=1.0)

    def _build_branding(self) -> None:
        """Render window controls, the app icon, the title/version block and the first divider."""
        sb = self.sidebar
        WindowTrafficLights(sb, self.app, bg_color=C["sidebar"]).pack(anchor="w", padx=16, pady=(12, 4))

        logo = ctk.CTkFrame(sb, fg_color="transparent")
        logo.pack(fill="x", padx=16, pady=(4, 12))
        logo_lbl = self._pack_logo(logo, LOGO_PX, side="left")
        lf = ctk.CTkFrame(logo, fg_color="transparent")
        lf.pack(side="left", fill="x", expand=True, padx=(10, 0))
        t_lbl = label(lf, "SecurePassGen", 14, weight="bold", anchor="w")
        t_lbl.pack(anchor="w")
        s_lbl = label(lf, f"v{VERSION} · 端到端加密", 10, "primary", anchor="w")
        s_lbl.pack(anchor="w", pady=(1, 0))
        for w in [sb, logo, lf, t_lbl, s_lbl] + ([logo_lbl] if logo_lbl is not None else []):
            self.app.bind_drag(w)

        divider(sb, pady=(0, 8))

    def _build_nav_buttons(self) -> None:
        """Create the grouped navigation buttons and the animated selection pill."""
        sb = self.sidebar
        for g_idx, (group, items) in enumerate(NAV):
            label(sb, group, 10, "text3", weight="bold", anchor="w").pack(
                fill="x", padx=20, pady=(4 if g_idx == 0 else 12, 4)
            )
            for key, icon, text in items:
                self._add_nav_button(sb, key, icon, text)

        self._nav_pill = ctk.CTkFrame(sb, width=PILL_W, height=PILL_H, corner_radius=2, fg_color=C["primary"])

    def _build_footer(self) -> None:
        """Pin the lock-now button and the hotkey hint to the sidebar bottom."""
        foot = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        foot.pack(side="bottom", fill="x", padx=12, pady=14)
        button(foot, "🔒  立即锁定", self.app.lock, "secondary", height=36).pack(fill="x")
        hk = self.app.hotkey.active_spec
        self.hint = label(foot, f"{hk} 显隐 · Ctrl+L 锁定" if hk else "Ctrl+L 锁定", 10, "text3")
        self.hint.pack(pady=(8, 0))

    def _bind_shell_events(self) -> None:
        """Wire layout sync, sidebar-leave hover cleanup, theme refresh and teardown hooks."""
        self.bind("<Configure>", self._sync_layout, add="+")
        self.sidebar.bind("<Leave>", self._on_sidebar_leave, add="+")
        self.app.on_theme_change(self._on_theme_refresh)
        self.bind("<Destroy>", self._on_shell_destroy, add="+")

    def _pack_logo(self, master, size_px: int, side: str = "top") -> ctk.CTkLabel | None:
        """Pack the app icon at `size_px` inside `master`; returns the label, or None if unavailable."""
        try:
            img = Image.open(self.app.icon_file)
            logo_lbl = ctk.CTkLabel(master, text="", image=ctk.CTkImage(img, img, size=(size_px, size_px)))
            logo_lbl.pack(side=side)
            return logo_lbl
        except Exception:
            return None

    def _add_nav_button(self, master, key: str, icon: str, text: str) -> None:
        """Create one sidebar navigation button wired to `navigate` plus hover tracking."""
        icon_img = render_aligned_icon(icon, C["text2"], size_px=NAV_ICON_PX)
        b = ctk.CTkButton(
            master,
            text=f" {text}" if icon_img is not None else f"  {icon}   {text}",
            image=icon_img,
            compound="left",
            anchor="w",
            height=NAV_BTN_H,
            corner_radius=NAV_BTN_RADIUS,
            font=f(13),
            fg_color="transparent",
            hover_color=C["hover"],
            hover=False,
            text_color=C["text2"],
            cursor="hand2",
            command=lambda k=key: self.navigate(k),
        )
        b.pack(fill="x", padx=12, pady=1)
        self.buttons[key] = b
        self._btn_icons[key] = icon
        self._btn_fg[key] = resolve_color(C["sidebar"])
        b.bind("<Enter>", lambda _e, k=key: self._on_nav_enter(k), add="+")
        b.bind("<Leave>", lambda _e, k=key: self._on_nav_leave(k), add="+")

    # ═══════════════════════════ Layout ═══════════════════════════
    def _sync_layout(self, ev=None) -> None:
        """Keep the content host and separator aligned with the (possibly scaled) sidebar width."""
        if ev is not None and ev.widget is not self:
            return
        if not self.winfo_exists():
            return
        w = self.winfo_width()
        if w < MIN_SHELL_WIDTH:
            return
        req_sb = self.sidebar.winfo_reqwidth()
        sb_px = req_sb if req_sb >= SIDEBAR_MIN_REQ else max(SIDEBAR_FALLBACK_W, round(SIDEBAR_W * scaling(self)))
        self._sb_px = sb_px
        cy = OFFSCREEN_Y if self._entering else 0
        self.content.place_configure(
            x=sb_px + SIDEBAR_CONTENT_GAP,
            y=cy,
            width=max(1, w - sb_px - SIDEBAR_CONTENT_GAP),
            relheight=1.0,
        )
        self._position_sidebar(self._sidebar_x)

    def _position_sidebar(self, x_px: float) -> None:
        """Slide the sidebar (and its separator) to absolute x offset `x_px`."""
        self._sidebar_x = x_px
        ix = round(x_px)
        try:
            if self.sidebar.winfo_exists():
                tk.Place.place_configure(self.sidebar, x=ix, y=0, relheight=1.0)
            if self._sep.winfo_exists():
                tk.Place.place_configure(self._sep, x=ix + self._sb_px, y=0, relheight=1.0)
        except tk.TclError:
            pass

    # ═══════════════════════════ Entrance / exit ═══════════════════════════
    def prepare_enter(self) -> None:
        """Park sidebar offscreen-left and hide content region so sidebar enters first over pure wallpaper."""
        self._entering = True
        self.update_idletasks()
        self._sync_layout()
        self._render_bg()
        self._position_sidebar(-float(self._sb_px + SIDEBAR_OFFSCREEN_PAD))
        cur_page = self.pages.get(self.current) if self.current else None
        if cur_page is not None:
            self.app.set_page_cards_alpha(cur_page, 0, force_layered=True)

    def animate_in(self, on_done=None) -> None:
        """Sequential unlock entrance: (b) slide sidebar in left->right, then (c) render & fade in active page."""
        if not self.winfo_exists():
            self._entering = False
            if on_done:
                on_done()
            return
        self._entering = True
        start_x = -float(self._sb_px + SIDEBAR_OFFSCREEN_PAD)
        cur_page = self.pages.get(self.current) if self.current else None
        target_alpha = self.app.target_card_alpha() if self.app.is_glass_active() else 255
        self._position_sidebar(start_x)
        w = max(self.winfo_width(), self._sb_px + 2)
        self.content.place_configure(
            x=self._sb_px + SIDEBAR_CONTENT_GAP,
            y=OFFSCREEN_Y,
            width=max(1, w - self._sb_px - SIDEBAR_CONTENT_GAP),
            relheight=1.0,
        )
        if cur_page is not None:
            self.app.set_page_cards_alpha(cur_page, 0, force_layered=True)

        def step_sidebar(p: float) -> None:
            self._position_sidebar(lerp(start_x, 0.0, p))

        def on_sidebar_done() -> None:
            if not self.winfo_exists():
                return
            self._position_sidebar(0.0)
            self._entering = False
            cw = max(self.winfo_width(), self._sb_px + 2)
            if cur_page is None or not cur_page.winfo_exists():
                self.content.place_configure(
                    x=self._sb_px + SIDEBAR_CONTENT_GAP,
                    y=0,
                    width=max(1, cw - self._sb_px - SIDEBAR_CONTENT_GAP),
                    relheight=1.0,
                )
                if on_done:
                    on_done()
                return
            self._reveal_entered_page(cur_page, target_alpha, cw, on_done)

        animate(self, "shell_enter", ENTER_SIDEBAR_MS, step_sidebar, easing=EASE_OUT, on_done=on_sidebar_done)

    def _reveal_entered_page(self, page: Page, target_alpha: int, content_w: int, on_done=None) -> None:
        """Place the active page over the wallpaper and fade its cards in after the sidebar lands."""
        self.app.set_page_cards_alpha(page, 0, force_layered=True)
        self.content.place_configure(
            x=self._sb_px + SIDEBAR_CONTENT_GAP,
            y=0,
            width=max(1, content_w - self._sb_px - SIDEBAR_CONTENT_GAP),
            relheight=1.0,
        )
        page.place_configure(x=0, y=0)
        tk.Misc.lift(page)
        if getattr(page, "_bg_dirty", False) or page._bg_item is None:
            page._render_bg()
        self.update_idletasks()

        def step_page(p: float) -> None:
            if page.winfo_exists():
                self.app.set_page_cards_alpha(page, round(lerp(0.0, float(target_alpha), p)), force_layered=True)

        def done_page() -> None:
            if page.winfo_exists():
                self.app.refresh_page_glass(page)
                page.animate_page_in()
            if on_done:
                on_done()

        animate(self, "shell_enter_page", ENTER_PAGE_MS, step_page, easing=EASE_OUT, on_done=done_page)

    def animate_out(self, on_done) -> None:
        """Slide sidebar back left and fade out active page cards until only wallpaper remains."""
        if not self.winfo_exists():
            on_done()
            return
        self._cancel_prewarm()
        end_x = -float(self._sb_px + SIDEBAR_OFFSCREEN_PAD)
        start_x = self._sidebar_x
        cur_page = self.pages.get(self.current) if self.current else None
        start_alpha = self.app.target_card_alpha() if self.app.is_glass_active() else 255

        def step(p: float) -> None:
            self._position_sidebar(lerp(start_x, end_x, p))
            if cur_page is not None and cur_page.winfo_exists():
                self.app.set_page_cards_alpha(cur_page, round(lerp(float(start_alpha), 0.0, p)), force_layered=True)

        def done() -> None:
            self._position_sidebar(end_x)
            if cur_page is not None and cur_page.winfo_exists():
                self.app.set_page_cards_alpha(cur_page, 0, force_layered=True)
            on_done()

        animate(self, "shell_exit", EXIT_SIDEBAR_MS, step, easing=EASE_IN_OUT, on_done=done)

    # ═══════════════════════════ Teardown & pending jobs ═══════════════════════════
    def _on_shell_destroy(self, ev=None) -> None:
        if ev is not None and ev.widget is not self:
            return
        self._cancel_prewarm()
        self._cancel_hover_check()
        cancel_subtree(self)

    def _cancel_job(self, attr: str) -> None:
        """Cancel the pending `after` job stored in `self.<attr>` and clear it."""
        job = getattr(self, attr, None)
        if job is not None:
            try:
                self.after_cancel(job)
            except Exception:
                pass
            setattr(self, attr, None)

    def _cancel_hover_check(self) -> None:
        self._cancel_job("_hover_check_job")

    def _pointer_in_widget(self, widget) -> bool:
        try:
            if not widget.winfo_exists() or not widget.winfo_ismapped():
                return False
            px, py = widget.winfo_pointerxy()
            rx, ry = widget.winfo_rootx(), widget.winfo_rooty()
            return rx <= px < rx + widget.winfo_width() and ry <= py < ry + widget.winfo_height()
        except Exception:
            return False

    def _schedule_hover_check(self) -> None:
        if self._hover_check_job is not None or not self.winfo_exists():
            return
        self._hover_check_job = self.after(HOVER_CHECK_MS, self._hover_check_tick)

    def _hover_check_tick(self) -> None:
        self._hover_check_job = None
        if not self.winfo_exists():
            return
        hk = self._hovered_nav
        if hk is None:
            return
        btn = self.buttons.get(hk)
        if hk == self.current or btn is None or not self._pointer_in_widget(btn):
            self._hovered_nav = None
            if hk != self.current and btn is not None:
                self._leave_nav(hk)
            return
        self._schedule_hover_check()

    # ═══════════════════════════ Nav hover & selection colors ═══════════════════════════
    def _animate_nav_fg(
        self,
        btn,
        key: str,
        start,
        end_color,
        duration_ms: int,
        on_done=None,
        apply_always: bool = False,
    ) -> None:
        """Tween one nav button background towards `end_color`, skipping frames once `key` turns current."""
        def apply_c(c: str) -> None:
            self._btn_fg[key] = c
            if (apply_always or key != self.current) and btn.winfo_exists():
                btn.configure(fg_color=c)

        animate_color(btn, "nav_fg", start, end_color, apply_c, duration_ms=duration_ms, on_done=on_done)

    def _finish_nav_idle(self, key: str, btn) -> None:
        """Settle a non-current nav button on the transparent sidebar background."""
        if key != self.current and btn.winfo_exists():
            btn.configure(fg_color="transparent")
            self._btn_fg[key] = resolve_color(C["sidebar"])

    def _finish_nav_active(self, key: str, btn) -> None:
        """Settle the current nav button on the active background."""
        if self.current == key and btn.winfo_exists():
            btn.configure(fg_color=C["nav_active"])
            self._btn_fg[key] = resolve_color(C["nav_active"])

    def _leave_nav(self, key: str) -> None:
        """Animate one nav button back to its transparent idle background."""
        if key == self.current or not self.winfo_exists():
            return
        btn = self.buttons.get(key)
        if btn is None or not btn.winfo_exists():
            return
        start = self._btn_fg.get(key, resolve_color(C["sidebar"]))
        self._animate_nav_fg(
            btn,
            key,
            start,
            C["sidebar"],
            NAV_LEAVE_MS,
            on_done=lambda: self._finish_nav_idle(key, btn),
        )

    def _clear_stale_nav_hovers(self, except_key: str | None = None) -> None:
        sidebar_hex = resolve_color(C["sidebar"]).upper()
        for k, btn in self.buttons.items():
            if k == self.current or k == except_key:
                continue
            cur_hex = self._btn_fg.get(k, sidebar_hex).upper()
            try:
                is_transparent = btn.cget("fg_color") == "transparent"
            except Exception:
                is_transparent = True
            if cur_hex != sidebar_hex or not is_transparent:
                self._leave_nav(k)

    def _on_sidebar_leave(self, _ev=None) -> None:
        if not self.winfo_exists():
            return
        if self._pointer_in_widget(self.sidebar):
            return
        self._hovered_nav = None
        self._cancel_hover_check()
        self._clear_stale_nav_hovers()

    def _cancel_prewarm(self) -> None:
        self._cancel_job("_prewarm_job")

    def _apply_nav_button_style(self, key: str, active: bool) -> None:
        btn = self.buttons[key]
        color_tok = C["primary"] if active else C["text2"]
        icon = self._btn_icons.get(key)
        icon_img = render_aligned_icon(icon, color_tok, size_px=NAV_ICON_PX) if icon else None
        if icon_img is not None:
            btn.configure(text_color=color_tok, image=icon_img)
        else:
            btn.configure(text_color=color_tok)

    def _on_theme_refresh(self) -> None:
        if not self.winfo_exists():
            return
        try:
            self.content.configure(bg=pick(C["bg"]))
        except tk.TclError:
            pass
        for k, btn in self.buttons.items():
            cancel_anim(btn, "nav_fg")
            if k == self.current:
                btn.configure(fg_color=C["nav_active"])
                self._apply_nav_button_style(k, True)
                self._btn_fg[k] = resolve_color(C["nav_active"])
            else:
                btn.configure(fg_color="transparent")
                self._apply_nav_button_style(k, False)
                self._btn_fg[k] = resolve_color(C["sidebar"])

    def _on_nav_enter(self, key: str) -> None:
        if not self.winfo_exists():
            return
        # Always clear any other button's hover state so fast sweeps never leave stuck highlights
        prev_hover = self._hovered_nav
        if prev_hover is not None and prev_hover != key:
            self._leave_nav(prev_hover)
        self._clear_stale_nav_hovers(except_key=key)
        if key == self.current:
            self._hovered_nav = None
            self._cancel_hover_check()
            return
        if self._hovered_nav == key:
            return
        self._hovered_nav = key
        btn = self.buttons[key]
        start = self._btn_fg.get(key, resolve_color(C["sidebar"]))
        self._animate_nav_fg(btn, key, start, C["hover"], NAV_HOVER_MS)
        self._schedule_hover_check()

    def _on_nav_leave(self, key: str) -> None:
        if not self.winfo_exists():
            return
        btn = self.buttons.get(key)
        if btn is not None and self._pointer_in_widget(btn):
            return
        if self._hovered_nav == key:
            self._hovered_nav = None
            self._cancel_hover_check()
        if key == self.current:
            return
        self._leave_nav(key)

    def _animate_nav_selection(self, prev_key: str | None, key: str) -> None:
        """Recolor only the outgoing & incoming buttons (O(1) instead of redrawing all 9 buttons)."""
        changed = [k for k in (prev_key, key) if k and k in self.buttons]
        if prev_key is None:
            changed = list(self.buttons.keys())
        for k in dict.fromkeys(changed):
            btn = self.buttons[k]
            start = self._btn_fg.get(k, resolve_color(C["sidebar"]))
            if k == key:
                self._apply_nav_button_style(k, True)
                self._animate_nav_fg(
                    btn,
                    k,
                    start,
                    C["nav_active"],
                    NAV_SELECT_MS,
                    on_done=lambda b=btn, kk=k: self._finish_nav_active(kk, b),
                    apply_always=True,
                )
            else:
                self._apply_nav_button_style(k, False)
                self._animate_nav_fg(
                    btn,
                    k,
                    start,
                    C["sidebar"],
                    NAV_SELECT_MS,
                    on_done=lambda b=btn, kk=k: self._finish_nav_idle(kk, b),
                )
        self._move_pill_to(key)

    def _move_pill_to(self, key: str) -> None:
        """Glide the selection pill to the vertical center of `key`'s nav button."""
        target_btn = self.buttons[key]
        if target_btn.winfo_height() <= 1:
            self.update_idletasks()
        if target_btn.winfo_height() <= 1:
            return
        sc = ctk.ScalingTracker.get_widget_scaling(self.sidebar) if hasattr(ctk, "ScalingTracker") else 1.0
        target_y = (target_btn.winfo_y() + (target_btn.winfo_height() - round(PILL_H * sc)) // 2) / sc
        if self._pill_y is None:
            self._pill_y = target_y
            self._nav_pill.place(x=PILL_X, y=round(target_y))
            self._nav_pill.lift()
            return
        start_y = self._pill_y

        def step_pill(p: float) -> None:
            self._pill_y = lerp(start_y, target_y, p)
            self._nav_pill.place(x=PILL_X, y=round(self._pill_y))
            self._nav_pill.lift()

        animate(self._nav_pill, "pill_y", PILL_ANIM_MS, step_pill, easing=EASE_OUT)

    # ═══════════════════════════ Page lifecycle ═══════════════════════════
    def _ensure_page(self, key: str) -> Page:
        """Lazily build `key`'s page, pre-render its wallpaper and cache it for O(1) switching."""
        if key not in self.pages:
            t0 = time.perf_counter()
            page = _page_class(key)(self.content, self.app)
            page.place(x=0, y=OFFSCREEN_Y, relwidth=1.0, relheight=1.0)
            self.update_idletasks()
            page._render_bg()
            self.pages[key] = page
            debug_log.log("NAV", "page_created", page=key, elapsed_ms=(time.perf_counter() - t0) * 1000.0)
        return self.pages[key]

    def _schedule_prewarm(self, initial_delay: int = PREWARM_DELAY_MS) -> None:
        """Arm the idle pre-warm job unless every page is already built."""
        self._cancel_prewarm()
        if any(k not in self.pages for k in NAV_ORDER):
            self._prewarm_job = self.after(initial_delay, self._prewarm_next)

    def _prewarm_next(self) -> None:
        self._prewarm_job = None
        if not self.winfo_exists() or getattr(self.app, "shell", None) is not self:
            return
        if getattr(self.app, "_drag_state", None) is not None or getattr(self.app, "_setting_theme", False):
            self._schedule_prewarm(PREWARM_RETRY_MS)
            return
        next_key = next((k for k in NAV_ORDER if k not in self.pages), None)
        if next_key is not None:
            self._ensure_page(next_key)
            self._schedule_prewarm(PREWARM_STEP_MS)

    def preload_all_pages(self, on_step=None) -> None:
        """Synchronously pre-create every page during startup loading screen for zero-lag transitions."""
        self._cancel_prewarm()
        for key in NAV_ORDER:
            if not self.winfo_exists():
                return
            self._ensure_page(key)
            if on_step is not None:
                on_step(key)

    def on_vault_locked(self) -> None:
        """Clear sensitive session data from preloaded pages when locking while keeping widgets warm."""
        cancel_anim(self, "page_switch")
        cancel_anim(self, "shell_enter")
        cancel_anim(self, "shell_enter_page")
        self._entering = False
        self._hovered_nav = None
        self._cancel_hover_check()
        self._clear_stale_nav_hovers()
        self._nav_seq += 1
        self._transitioning_out = None
        self._reset_page("generator", self._clear_generator_page)
        self._reset_page("entropy", self._clear_entropy_page)
        self._reset_page("ssh", self._clear_ssh_page)
        self._reset_page("vault", self._clear_vault_page)
        self._reset_page("health", self._clear_health_page)

    def _reset_page(self, key: str, clear) -> None:
        """Run one page's sensitive-state wipe, ignoring missing or already-destroyed pages."""
        page = self.pages.get(key)
        if page is None or not page.winfo_exists():
            return
        try:
            clear(page)
        except Exception:
            pass

    def _clear_generator_page(self, page: Page) -> None:
        page._clear_history()

    def _clear_entropy_page(self, page: Page) -> None:
        page.reset()
        page.pw_var.set("")

    def _clear_ssh_page(self, page: Page) -> None:
        page.pair = None
        page._set_box(page.pub_box, "")
        page._set_box(page.priv_box, "")
        page.fp.configure(text="")

    def _clear_vault_page(self, page: Page) -> None:
        page._rev = -1
        page._selected_id = None
        page._entries_by_id.clear()
        page.tree.delete(*page.tree.get_children())
        page._show_empty_inspector()

    def _clear_health_page(self, page: Page) -> None:
        page._rev = -1

    # ═══════════════════════════ Navigation ═══════════════════════════
    def navigate(self, key: str, animate_transition: bool = True) -> None:
        """Show page `key`; re-show it in place when already visible, else run a page transition."""
        if key not in self.buttons:
            key = DEFAULT_PAGE_KEY
        if (
            key == self.current
            and key in self.pages
            and self.pages[key].winfo_y() == 0
            and self._transitioning_out is None
        ):
            self.pages[key].on_show()
            return

        t0 = time.perf_counter()
        self._cancel_prewarm()
        cancel_anim(self, "page_switch")
        self._nav_seq += 1
        seq = self._nav_seq
        self._park_stale_outgoing_page(key)

        prev_key = self.current
        prev_page = self.pages.get(prev_key) if prev_key else None
        was_warm = key in self.pages

        self.current = key
        self.app.settings.last_page = key
        self._animate_nav_selection(prev_key, key)

        if key != "sync" and hasattr(self.app, "notice_island") and self.app.notice_island.winfo_ismapped():
            self.app.notice_island.hide()

        new_page = self._ensure_page(key)
        new_page.on_show()
        if getattr(new_page, "_bg_dirty", False) or new_page._bg_item is None:
            new_page._render_bg()

        if not self._should_animate_switch(animate_transition, prev_page, new_page):
            self._switch_page_instant(new_page, prev_page, prev_key, key, was_warm, t0)
            return
        self._switch_page_animated(new_page, prev_page, prev_key, key, was_warm, seq, t0)

    def _park_stale_outgoing_page(self, key: str) -> None:
        """Park a page that was mid-fade when a newer navigation interrupted it."""
        stale = self._transitioning_out
        if stale is None:
            return
        self._transitioning_out = None
        if stale.winfo_exists() and stale is not self.pages.get(key):
            stale.place_configure(x=0, y=OFFSCREEN_Y)
            stale._glass_dirty = True

    def _should_animate_switch(self, animate_transition: bool, prev_page, new_page) -> bool:
        """Animate only when both pages exist and the shell itself is on-screen."""
        return (
            animate_transition
            and prev_page is not None
            and prev_page is not new_page
            and prev_page.winfo_exists()
            and self.winfo_y() < HIDDEN_Y_THRESHOLD
            and self.app.is_shown()
        )

    def _lift_overlays(self) -> None:
        """Keep the toast and notice island above the freshly placed page."""
        if self.app.toast.winfo_ismapped():
            self.app.toast.lift()
        if hasattr(self.app, "notice_island") and self.app.notice_island.winfo_ismapped():
            self.app.notice_island.lift()

    def _switch_page_instant(self, new_page, prev_page, prev_key, key, was_warm, t0) -> None:
        """Place the incoming page immediately (no fade) and park the outgoing one."""
        if getattr(new_page, "_glass_dirty", False):
            self.app.refresh_page_glass(new_page)
        new_page.place_configure(x=0, y=0)
        tk.Misc.lift(new_page)
        if prev_page is not None and prev_page is not new_page and prev_page.winfo_exists():
            prev_page.place_configure(x=0, y=OFFSCREEN_Y)
        self._lift_overlays()
        new_page.animate_page_in()
        debug_log.log(
            "NAV",
            "navigate",
            src=prev_key or "none",
            dst=key,
            warm=was_warm,
            animated=False,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )
        self._schedule_prewarm()

    def _switch_page_animated(self, new_page, prev_page, prev_key, key, was_warm, seq, t0) -> None:
        """Lock-style two-phase page transition outside the sidebar.

        Phase 1 fades the outgoing page objects out to pure wallpaper, phase 2 reverses
        the animation to fade the incoming page objects in.
        """
        self._transitioning_out = prev_page
        target_alpha = self.app.target_card_alpha() if self.app.is_glass_active() else 255

        def step_out(p: float) -> None:
            if seq != self._nav_seq or not prev_page.winfo_exists():
                return
            self.app.set_page_cards_alpha(prev_page, round(lerp(float(target_alpha), 0.0, p)), force_layered=True)

        def on_out_done() -> None:
            if seq != self._nav_seq or not self.winfo_exists():
                return
            self._transitioning_out = None
            if prev_page.winfo_exists():
                self.app.set_page_cards_alpha(prev_page, 0, force_layered=True)
                prev_page.place_configure(x=0, y=OFFSCREEN_Y)
                prev_page._glass_dirty = True

            if not new_page.winfo_exists():
                return
            self.app.set_page_cards_alpha(new_page, 0, force_layered=True)
            new_page.place_configure(x=0, y=0)
            tk.Misc.lift(new_page)
            self._lift_overlays()
            self._fade_page_in(new_page, target_alpha, seq)

        animate(self, "page_switch", SWITCH_OUT_MS, step_out, easing=EASE_IN, on_done=on_out_done)
        debug_log.log(
            "NAV",
            "navigate",
            src=prev_key or "none",
            dst=key,
            warm=was_warm,
            animated=True,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    def _fade_page_in(self, new_page, target_alpha: int, seq: int) -> None:
        """Fade the incoming page cards in, then refresh glass and re-arm pre-warming."""

        def step_in(p: float) -> None:
            if seq != self._nav_seq or not new_page.winfo_exists():
                return
            self.app.set_page_cards_alpha(new_page, round(lerp(0.0, float(target_alpha), p)), force_layered=True)

        def on_in_done() -> None:
            if seq != self._nav_seq or not new_page.winfo_exists():
                return
            self.app.refresh_page_glass(new_page)
            new_page.animate_page_in()
            self._schedule_prewarm()

        animate(self, "page_switch", SWITCH_IN_MS, step_in, easing=EASE_OUT, on_done=on_in_done)

    # ═══════════════════════════ Public shell services ═══════════════════════════
    def vault_changed(self) -> None:
        """Notify every preloaded page that the vault contents changed."""
        for p in self.pages.values():
            p.on_vault_changed()

    def focus_default(self) -> None:
        """Move keyboard focus to the current page's default widget."""
        if self.current and self.current in self.pages:
            self.pages[self.current].focus_default()

    def dispatch_shortcut(self, action: str) -> None:
        """Forward a shortcut action to the current page."""
        if self.current and self.current in self.pages:
            self.pages[self.current].on_shortcut(action)

    def refresh_hint(self) -> None:
        """Re-render the footer hotkey hint (the global hotkey spec may have changed)."""
        hk = self.app.hotkey.active_spec
        self.hint.configure(text=f"{hk} 显隐 · Ctrl+L 锁定" if hk else "Ctrl+L 锁定")

    def refresh_backdrop(self, force: bool = False) -> None:
        """Re-render this canvas wallpaper and every page's aligned wallpaper."""
        super().refresh_backdrop(force=force)
        for p in self.pages.values():
            p.refresh_backdrop(force=force)
