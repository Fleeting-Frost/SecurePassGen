"""Main application window: lifecycle, tray, global hotkey, clipboard guard, auto-lock."""

from __future__ import annotations

import queue
import re
import threading
import time
import tkinter as tk
import traceback
from collections.abc import Callable

import customtkinter as ctk
from PIL import Image

from .. import APP_NAME, APP_TITLE
from ..core import debug_log, paths
from ..core.generator import PasswordOptions, generate_password
from ..core.lockout import LockoutTracker
from ..core.settings import Settings
from ..core.vault import Vault
from ..platform import win32
from ..platform.tray import Tray
from .animator import animate, cancel_all, cancel_anim, cancel_subtree, lerp
from .backdrop import BackdropManager, WallpaperCanvas
from .lock_screen import LockScreen
from .theme import C, f, get_theme_morph, install_ctk_color_morph, is_dark, pick, set_theme_morph, style_ttk
from .widgets import NoticeIsland, Toast, WindowTrafficLights

WINDOW_W = 1180
WINDOW_H = 760

# ── Timers (milliseconds unless noted) ─────────────────────
BORDERLESS_DELAY_MS = 10       # reapply borderless styling once the HWND exists
STARTUP_DELAY_MS = 20          # defer preloading until the window is mapped
QUEUE_POLL_MS = 40             # main-thread call_soon queue drain cadence
BOOT_FOCUS_DELAY_MS = 40       # focus hand-off right after the boot/lock transition
FOCUS_DELAY_MS = 60            # focus hand-off after (re)showing the window
LOCK_FOCUS_DELAY_MS = 80       # focus hand-off when mounting the lock screen
AUTO_LOCK_TICK_MS = 5000       # idle auto-lock poll interval
LOCK_BREATH_MS = 35            # breath between shell fade-out and lock card slide-up
HOTKEY_ERROR_DELAY_MS = 1500   # let the toast queue settle before warning about the hotkey
HOTKEY_ERROR_TOAST_MS = 5000
ERROR_TOAST_MS = 4000
LOGIN_TOAST_MS = 6000
LOGIN_TOAST_SHORT_MS = 2600
QUIT_DESTROY_DELAY_MS = 10     # let the quit callbacks settle before destroying the window
THEME_MORPH_MS = 280
THEME_MORPH_INTERVAL_MS = 30
THEME_POLARITY_EPSILON = 0.01  # morph delta below this is treated as "no polarity change"

# ── Layout / painting ──────────────────────────────────────
GEOMETRY_MARGIN_PX = 80        # keep at least this much of the window on-screen
OFFSCREEN_Y = 2000             # parked position for preloaded / hidden screens
HIDDEN_Y_THRESHOLD = 1000      # y >= this means "parked offscreen"
TRAY_ICON_PX = 64
MIN_CARD_OPACITY_PCT = 40
MAX_CARD_OPACITY_PCT = 100
ALPHA_PERCENT_SCALE = 2.55     # 0..100 percent -> 0..255 alpha
MAX_LAYERED_ALPHA = 255        # fully opaque layered-window alpha
QUICK_GEN_MIN_LENGTH = 16      # floor for the tray "quick generate" length
SECONDS_PER_MINUTE = 60

# ── In-window shortcuts ────────────────────────────────────
LOCK_SEQUENCES: tuple[str, ...] = ("<Control-l>", "<Control-L>")
PAGE_SHORTCUT_KEYS: tuple[str, ...] = (
    "generator", "entropy", "ssh", "vault", "health", "sync", "settings", "about", "license",
)
ACTION_SHORTCUTS: dict[str, tuple[str, ...]] = {
    "generate": ("<Control-g>", "<Control-G>"),
    "copy_primary": ("<Control-Shift-C>", "<Control-Shift-c>"),
    "find": ("<Control-f>", "<Control-F>"),
    "new": ("<Control-n>", "<Control-N>"),
}


class ClipboardGuard:
    """Copies secrets and wipes them from the clipboard after a timeout."""

    def __init__(self, app: "App") -> None:
        self.app = app
        self._job: str | None = None
        self._text: str | None = None

    def copy(self, text: str, what: str = "密码", sensitive: bool = True) -> None:
        if not text:
            self.app.toast.show(f"{what}为空", "warning")
            return
        debug_log.log("CLIPBOARD", "copy", what=what, length=len(text), sensitive=sensitive)
        if not win32.set_clipboard_text(text, sensitive):
            self.app.clipboard_clear()
            self.app.clipboard_append(text)
        secs = self.app.settings.clipboard_clear_seconds
        self._cancel_timer()
        if sensitive and secs > 0:
            self._text = text
            self._job = self.app.after(secs * 1000, self._clear)
            self.app.toast.show(f"{what}已复制，{secs} 秒后自动清除", "success")
        else:
            self._text = None
            self.app.toast.show(f"{what}已复制", "success")

    def _cancel_timer(self) -> None:
        """Drop any pending auto-clear timer without touching the clipboard."""
        if self._job is not None:
            self.app.after_cancel(self._job)
            self._job = None

    def _clear(self) -> None:
        self._job = None
        if self._text is not None:
            debug_log.log("CLIPBOARD", "clear")
            win32.clear_clipboard_if(self._text)
            self._text = None

    def clear_now(self) -> None:
        """Cancel the pending timer and wipe the clipboard immediately."""
        self._cancel_timer()
        self._clear()


class App(ctk.CTk):
    """Borderless main window owning vault state, tray, hotkey, clipboard guard and theming."""

    def __init__(self, instance: win32.SingleInstance, start_hidden: bool = False) -> None:
        """Build the window, wire tray/hotkey/shortcuts and kick off UI preloading."""
        self.settings = Settings.load(paths.settings_file())
        debug_log.configure(self.settings.debug_mode, paths.debug_log_file())
        install_ctk_color_morph()
        self._init_appearance_mode()
        super().__init__(fg_color=C["bg"])
        self._init_state(instance)
        self._configure_window()
        self._log_startup()
        self._build_overlays()
        self._init_tray_and_hotkey(start_hidden)
        self._start_background_loops()
        self._begin_startup_flow()

    def _init_appearance_mode(self) -> None:
        """Apply the stored appearance mode, tracking the system mode when requested."""
        ctk.set_appearance_mode(self.settings.theme)
        if self.settings.theme == "system":
            try:
                ctk.AppearanceModeTracker.init_appearance_mode()
            except Exception:
                pass

    def _init_state(self, instance: win32.SingleInstance) -> None:
        """Create the non-widget collaborators and reset per-session state flags."""
        self.instance = instance
        self.vault = Vault(paths.data_dir())
        self.lockout = LockoutTracker(paths.data_dir())
        self.icon_file = paths.icon_path()
        self._q: queue.Queue = queue.Queue()
        self._theme_listeners: list = []
        self._glass_widgets: list[tuple] = []
        self._hidden_dialogs: list = []
        self._session_seq = 0
        self._locking = False
        self._theme_seq = 0
        self._setting_theme = False
        self._drag_state: tuple[int, int, int, int, int, int] | None = None
        self.shell = None
        self.lock_screen = None
        self._boot_screen = None
        self.backdrop = BackdropManager(self)

    def _configure_window(self) -> None:
        """Apply borderless chrome, geometry, icon and the external theme tracker hook."""
        self.title(APP_TITLE)
        self.resizable(False, False)
        self.overrideredirect(True)
        self.geometry(self._initial_geometry())
        try:
            self.iconbitmap(self.icon_file)
        except Exception:
            pass
        self.protocol("WM_DELETE_WINDOW", self.on_close_request)
        # IMPORTANT: Do NOT name this method `_report_exception` — that collides with tk.Misc._report_exception(self)!
        self.report_callback_exception = self._handle_callback_exception
        style_ttk(self)
        try:
            ctk.AppearanceModeTracker.add(self._on_external_appearance_change, self)
        except Exception:
            pass

    def _log_startup(self) -> None:
        """Emit the startup breadcrumb with Tk/Ctk versions and the resolved theme."""
        debug_log.log(
            "APP",
            "startup",
            tk_version=tk.TkVersion,
            ctk_version=getattr(ctk, "__version__", "?"),
            theme=self.settings.theme,
            is_dark=is_dark(),
            geometry=self.geometry(),
            debug_mode=self.settings.debug_mode,
        )

    def _build_overlays(self) -> None:
        """Create the toast, notice island and clipboard guard, then enforce borderless chrome."""
        self.toast = Toast(self)
        self.notice_island = NoticeIsland(self)
        self.clipboard_guard = ClipboardGuard(self)
        self.after(BORDERLESS_DELAY_MS, lambda: win32.apply_borderless_window(self._hwnd()))

    def _init_tray_and_hotkey(self, start_hidden: bool) -> None:
        """Wire the global hotkey and tray menu to main-thread callbacks."""
        self.hotkey = win32.GlobalHotkey(lambda: self.call_soon(self.toggle_from_hotkey))
        self.tray = Tray(self._tray_image(), APP_NAME,
                         on_toggle=lambda: self.call_soon(self.toggle_from_tray),
                         on_generate=lambda: self.call_soon(self.quick_generate),
                         on_vault=lambda: self.call_soon(lambda: self.open_page("vault")),
                         on_health=lambda: self.call_soon(lambda: self.open_page("health")),
                         on_lock_toggle=lambda: self.call_soon(self._tray_lock_toggle),
                         on_quit=lambda: self.call_soon(self.quit_app),
                         is_visible=lambda: self._visible_flag,
                         is_locked=lambda: not self.vault.is_unlocked,
                         hotkey_label=lambda: self.hotkey.active_spec)
        self._visible_flag = True
        self._start_minimized_boot = bool((start_hidden or self.settings.start_minimized) and self.vault.exists())

    def _start_background_loops(self) -> None:
        """Bind shortcuts and start the queue drain, auto-lock tick, tray and global hotkey."""
        self._bind_shortcuts()
        self.after(QUEUE_POLL_MS, self._drain_queue)
        self.after(AUTO_LOCK_TICK_MS, self._auto_lock_tick)
        self.instance.listen(lambda: self.call_soon(self.show_window))
        self.tray.start()
        self.apply_hotkey(notify=True)
        self.tray.refresh(locked=True)

    def _begin_startup_flow(self) -> None:
        """Withdraw for a minimized boot, otherwise show the Loading card while preloading."""
        if self._start_minimized_boot:
            self.withdraw()
            self._visible_flag = False
        else:
            self._show_boot_screen()
        self.after(STARTUP_DELAY_MS, self._preload_all_ui)

    # ── threading helpers ─────────────────────────────────────────
    def call_soon(self, fn: Callable[[], None]) -> None:
        """Thread-safe: schedule fn on the Tk main thread."""
        self._q.put(fn)

    def _drain_queue(self) -> None:
        """Run every queued main-thread callback, then reschedule the poll."""
        try:
            while True:
                fn = self._q.get_nowait()
                try:
                    fn()
                except Exception:
                    debug_log.log_exception("App._drain_queue")
                    traceback.print_exc()
        except queue.Empty:
            pass
        try:
            if self.winfo_exists():
                self.after(QUEUE_POLL_MS, self._drain_queue)
        except tk.TclError:
            pass

    def run_bg(
        self,
        work: Callable[[], object],
        on_done: Callable[[object], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
    ) -> None:
        """Run `work` on a daemon thread and marshal its result/error back to Tk."""
        def runner():
            try:
                res = work()
            except Exception as exc:  # noqa: BLE001
                debug_log.log_exception("App.run_bg")
                if on_error:
                    self.call_soon(lambda e=exc: on_error(e))
                else:
                    traceback.print_exc()
                return
            if on_done:
                self.call_soon(lambda: on_done(res))
        threading.Thread(target=runner, daemon=True).start()

    def _handle_callback_exception(self, exc, val, tb) -> None:
        """Log an unhandled Tk callback error and surface it as an error toast."""
        debug_log.log_exception("Tk.report_callback_exception", (exc, val, tb))
        traceback.print_exception(exc, val, tb)
        try:
            if self.winfo_exists():
                self.toast.show(f"发生错误：{val}", "error", ERROR_TOAST_MS)
        except Exception:
            pass

    def apply_debug_mode(self) -> None:
        """Re-configure debug logging after the setting is toggled."""
        debug_log.configure(self.settings.debug_mode, paths.debug_log_file())
        if self.settings.debug_mode:
            debug_log.log("APP", "debug_mode_applied", enabled=True, theme=self.settings.theme)

    def _initial_geometry(self) -> str:
        """Center the window, honouring a saved on-screen position."""
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        x = max(0, (sw - WINDOW_W) // 2)
        y = max(0, (sh - WINDOW_H) // 2)
        saved = (self.settings.window_geometry or "").strip()
        m = re.search(r"([+-]\d+)([+-]\d+)$", saved)
        if m:
            px, py = int(m.group(1)), int(m.group(2))
            if -WINDOW_W // 2 <= px <= sw - GEOMETRY_MARGIN_PX and 0 <= py <= sh - GEOMETRY_MARGIN_PX:
                x, y = px, py
        return f"{WINDOW_W}x{WINDOW_H}+{x}+{y}"

    def minimize_window(self) -> None:
        """Minimize the borderless window through the platform helper."""
        debug_log.log("WINDOW", "minimize")
        win32.minimize_window(self._hwnd())

    def bind_drag(self, widget: tk.Misc, guard: Callable[[tk.Event], bool] | None = None) -> None:
        """Bind smooth non-modal window dragging (never calls hazardous WM_NCLBUTTONDOWN)."""
        widget.bind("<ButtonPress-1>", lambda e, g=guard: self._on_drag_start(e, g), add="+")
        widget.bind("<B1-Motion>", self._on_drag_motion, add="+")
        widget.bind("<ButtonRelease-1>", self._on_drag_end, add="+")

    def _on_drag_start(self, ev: tk.Event, guard: Callable[[tk.Event], bool] | None = None) -> None:
        if guard is not None:
            try:
                if not guard(ev):
                    self._drag_state = None
                    return
            except Exception:
                self._drag_state = None
                return
        hwnd = self._hwnd()
        cur = win32.get_cursor_pos()
        pos = win32.get_window_pos(hwnd)
        if cur is None:
            cur = (int(getattr(ev, "x_root", 0)), int(getattr(ev, "y_root", 0)))
        if pos is None:
            pos = (self.winfo_x(), self.winfo_y())
        self._drag_state = (cur[0], cur[1], pos[0], pos[1], pos[0], pos[1])
        debug_log.log("WINDOW", "drag_start", x=pos[0], y=pos[1])

    def _on_drag_motion(self, ev: tk.Event) -> None:
        st = self._drag_state
        if st is None:
            return
        scx, scy, wx, wy, lx, ly = st
        cur = win32.get_cursor_pos()
        if cur is None:
            cur = (int(getattr(ev, "x_root", scx)), int(getattr(ev, "y_root", scy)))
        nx = wx + (cur[0] - scx)
        ny = wy + (cur[1] - scy)
        if nx == lx and ny == ly:
            return
        self._drag_state = (scx, scy, wx, wy, nx, ny)
        if win32.IS_WINDOWS:
            win32.move_window(self._hwnd(), nx, ny)
        else:
            self.geometry(f"+{nx}+{ny}")

    def _on_drag_end(self, _ev: tk.Event | None = None) -> None:
        st = self._drag_state
        if st is not None:
            self._drag_state = None
            debug_log.log("WINDOW", "drag_end", x=st[4], y=st[5])

    def start_drag(self, event: tk.Event | None = None) -> None:
        """Backwards-compatible entry point delegating to non-modal drag."""
        if event is not None:
            self._on_drag_start(event)

    # ── widget / listener cleanup ─────────────────────────────────
    def _cleanup_widget_refs(self, root_widget: tk.Misc | None) -> None:
        """Strip child glass styles and prune listeners before destroying a top-level screen."""
        if root_widget is None:
            return
        belongs = self._make_belong_predicate(root_widget)

        # Cancel animations on this subtree BEFORE tearing down HWNDs
        cancel_subtree(root_widget)

        # Strip WS_EX_LAYERED from doomed child glass HWNDs and prune _glass_widgets
        self._glass_widgets = self._prune_glass_widgets(belongs)

        # Prune theme listeners bound to destroyed widgets
        self._prune_theme_listeners(belongs)

    def _make_belong_predicate(self, root_widget: tk.Misc) -> Callable[[tk.Misc], bool]:
        """Build a predicate telling whether a widget still lives under `root_widget`."""
        try:
            root_path = str(root_widget)
        except Exception:
            root_path = ""
        prefix = root_path + "." if root_path else ""

        def _belongs(w: tk.Misc) -> bool:
            if w is root_widget:
                return True
            try:
                if not w.winfo_exists():
                    return True
                wp = str(w)
                return bool(root_path and (wp == root_path or wp.startswith(prefix)))
            except Exception:
                return True

        return _belongs

    def _prune_glass_widgets(self, belongs: Callable[[tk.Misc], bool]) -> list[tuple]:
        """Strip glass layers from doomed widgets and return only the survivors."""
        kept_glass = []
        for w, owner in self._glass_widgets:
            if belongs(w) or (owner is not None and belongs(owner)):
                try:
                    if w.winfo_exists():
                        win32.set_child_glass(w.winfo_id(), MAX_LAYERED_ALPHA, enabled=False)
                except Exception:
                    pass
            else:
                kept_glass.append((w, owner))
        return kept_glass

    def _prune_theme_listeners(self, belongs: Callable[[tk.Misc], bool]) -> None:
        """Drop theme listeners owned by widgets inside the doomed subtree."""
        kept_listeners = []
        for fn in self._theme_listeners:
            owner = getattr(fn, "__self__", None)
            if owner is not None and isinstance(owner, tk.Misc) and belongs(owner):
                continue
            kept_listeners.append(fn)
        self._theme_listeners = kept_listeners

    def _destroy_widget_tree(self, widget: tk.Misc) -> None:
        """Destroy a widget tree, tolerating an already-dead Tk path."""
        try:
            if widget.winfo_exists():
                widget.destroy()
        except tk.TclError:
            pass

    def _destroy_shell(self) -> None:
        """Tear down the unlocked shell and release its glass HWNDs."""
        shell = self.shell
        self.shell = None
        if shell is None:
            return
        debug_log.log("UI", "destroy_shell_start", pages=list(shell.pages.keys()))
        try:
            shell._cancel_prewarm()
        except Exception:
            pass
        self._cleanup_widget_refs(shell)
        self._destroy_widget_tree(shell)
        debug_log.log("UI", "destroy_shell_done")

    def _destroy_lock_screen(self) -> None:
        """Tear down the lock screen and release its glass HWNDs."""
        ls = self.lock_screen
        self.lock_screen = None
        if ls is None:
            return
        debug_log.log("UI", "destroy_lock_screen_start")
        self._cleanup_widget_refs(ls)
        self._destroy_widget_tree(ls)
        debug_log.log("UI", "destroy_lock_screen_done")

    # ── screens & startup preloading ──────────────────────────────
    def _show_boot_screen(self) -> None:
        """Show LockScreen in centered Loading mode (same wallpaper + glass card) while preloading."""
        if self._boot_screen is not None and self._boot_screen.winfo_exists():
            return
        self._cache_wallpaper()
        self._destroy_lock_screen()
        self.lock_screen = LockScreen(self, start_hidden_below=False, loading_mode=True)
        self.lock_screen.place(x=0, y=0, relwidth=1.0, relheight=1.0)
        self._boot_screen = self.lock_screen
        self.show_window()
        tk.Misc.lift(self.lock_screen)
        self.update_idletasks()
        self._render_lock_screen_bg()
        self.update()

    def _cache_wallpaper(self) -> None:
        """Warm the shared backdrop photo for the current window size."""
        try:
            self.backdrop.get_photo(WINDOW_W, WINDOW_H)
        except Exception:
            pass

    def _render_lock_screen_bg(self) -> None:
        """Repaint the lock screen wallpaper once its geometry is settled."""
        if self.lock_screen is None or not self.lock_screen.winfo_exists():
            return
        self.lock_screen._render_bg()
        self.update_idletasks()

    def _raise_overlays(self) -> None:
        """Keep the toast and notice island above whichever screen is mounted."""
        if self.toast.winfo_ismapped():
            self.toast.lift()
        if self.notice_island.winfo_ismapped():
            self.notice_island.lift()

    def _dismiss_boot_screen(self) -> None:
        """Forget the boot screen, destroying it when it is not the live lock screen."""
        boot = self._boot_screen
        self._boot_screen = None
        if boot is not None and boot is not self.lock_screen:
            self._destroy_widget_tree(boot)

    def _keep_boot_on_top(self) -> None:
        """Keep the Loading card above the pages being preloaded behind it."""
        if self._boot_screen is not None and self._boot_screen.winfo_exists():
            try:
                tk.Misc.lift(self._boot_screen)
            except tk.TclError:
                pass

    def _preload_all_ui(self) -> None:
        """Preload wallpaper cache, Shell, all 9 pages, and seamlessly transition Loading -> LockScreen."""
        if not self.winfo_exists():
            return

        t0 = time.perf_counter()
        self._keep_boot_on_top()
        self._cache_wallpaper()
        if not self._start_minimized_boot:
            self._keep_boot_on_top()
            self.update()

        self._ensure_preloaded_shell()
        self._finish_preload_transition()

        debug_log.log(
            "UI",
            "startup_preload_done",
            pages=len(self.shell.pages) if self.shell else 0,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    def _ensure_preloaded_shell(self) -> None:
        """Build the shell offscreen and prewarm every page behind the boot screen."""
        from .shell import Shell

        if self.shell is not None and self.shell.winfo_exists():
            return
        self.shell = Shell(self)
        self.shell.place(x=0, y=OFFSCREEN_Y, relwidth=1.0, relheight=1.0)
        self._keep_boot_on_top()
        self.update_idletasks()

        def _on_page_preloaded(_key: str):
            self._keep_boot_on_top()
            if not self._start_minimized_boot:
                self.update()

        self.shell.preload_all_pages(on_step=_on_page_preloaded)
        self.shell.place_configure(x=0, y=OFFSCREEN_Y, relwidth=1.0, relheight=1.0)

    def _finish_preload_transition(self) -> None:
        """Swap the Loading card for the real lock screen, or slide it in seamlessly."""
        if self._start_minimized_boot or self.lock_screen is None or not self.lock_screen.winfo_exists():
            self._show_lock_screen(start_hidden_below=False, keep_shell=True)
            self.update_idletasks()
            self._render_lock_screen_bg()
            self._dismiss_boot_screen()
            if not self._start_minimized_boot:
                self.after(BOOT_FOCUS_DELAY_MS, self._focus_default)
            return
        # Seamless transition on the same LockScreen: fade out Loading text -> slide card down -> show lock UI
        self._boot_screen = None
        tk.Misc.lift(self.lock_screen)
        self._raise_overlays()
        self.lock_screen.transition_from_loading(
            on_done=lambda: self.after(BOOT_FOCUS_DELAY_MS, self._focus_default)
        )

    def _hide_shell(self) -> None:
        """Park preloaded Shell offscreen and wipe sensitive widgets without destroying pages."""
        if self.shell is None or not self.shell.winfo_exists():
            return
        try:
            self.shell._cancel_prewarm()
            self.shell.on_vault_locked()
            self.shell.place_configure(x=0, y=OFFSCREEN_Y, relwidth=1.0, relheight=1.0)
        except tk.TclError:
            pass

    def _show_lock_screen(self, start_hidden_below: bool = False, keep_shell: bool = True) -> None:
        """Mount the lock screen, hiding (or destroying) the unlocked shell."""
        if self.notice_island.winfo_ismapped():
            self.notice_island.hide()
        if keep_shell:
            self._hide_shell()
        else:
            self._destroy_shell()
        if self.lock_screen is None or not self.lock_screen.winfo_exists():
            self.lock_screen = LockScreen(self, start_hidden_below=start_hidden_below)
            self.lock_screen.place(x=0, y=0, relwidth=1.0, relheight=1.0)
        tk.Misc.lift(self.lock_screen)
        self._keep_boot_on_top()
        self._raise_overlays()
        if self._boot_screen is None:
            self.after(LOCK_FOCUS_DELAY_MS, self._focus_default)

    def on_unlocked(self, message: str | None = None) -> None:
        """Animate out of the lock screen and mount the shell on the saved page."""
        toast_msg = message or f"已解锁 · {len(self.vault.entries)} 条密码"
        toast_ms = LOGIN_TOAST_MS if message else LOGIN_TOAST_SHORT_MS
        self._session_seq += 1
        seq = self._session_seq
        animated = self.lock_screen is not None and self.is_shown()
        debug_log.log("UI", "on_unlocked", seq=seq, entries=len(self.vault.entries), animated=animated)

        if not animated:
            self._complete_unlock(seq, toast_msg, toast_ms, animated=False)
            return
        self.lock_screen.animate_out(lambda: self._complete_unlock(seq, toast_msg, toast_ms, animated=True))

    def _complete_unlock(self, seq: int, toast_msg: str, toast_ms: int, animated: bool) -> None:
        """Build/refresh the shell once the lock screen is gone (guarded by the session seq)."""
        if seq != self._session_seq or not self.vault.is_unlocked or not self.winfo_exists():
            return
        t0 = time.perf_counter()
        self._destroy_lock_screen()
        self._ensure_shell_for_unlock(animated)
        self.shell.vault_changed()
        self.shell.navigate(self.settings.last_page, animate_transition=False)
        if animated:
            self.shell.prepare_enter()
            self.shell.place_configure(x=0, y=0, relwidth=1.0, relheight=1.0)
            tk.Misc.lift(self.shell)
            self.update_idletasks()
            self.shell.animate_in()
        else:
            self._settle_shell_after_unlock()
        self._raise_overlays()
        self.tray.refresh(locked=False)
        self.toast.show(toast_msg, "login_success", toast_ms)
        debug_log.log("UI", "shell_ready", seq=seq, page=self.settings.last_page,
                      elapsed_ms=(time.perf_counter() - t0) * 1000.0)

    def _ensure_shell_for_unlock(self, animated: bool) -> None:
        """Create the shell if needed and park it at its entry position."""
        from .shell import Shell

        if self.shell is None or not self.shell.winfo_exists():
            self.shell = Shell(self)
            self.shell.place(x=0, y=OFFSCREEN_Y if animated else 0, relwidth=1.0, relheight=1.0)

    def _settle_shell_after_unlock(self) -> None:
        """Place the shell on-screen without animation and refresh the current page glass."""
        self.shell._position_sidebar(0.0)
        self.shell.place_configure(x=0, y=0, relwidth=1.0, relheight=1.0)
        tk.Misc.lift(self.shell)
        cur_page = self._current_page()
        if cur_page is not None:
            self.refresh_page_glass(cur_page)
        self.update_idletasks()

    def lock(self, reason: str = "密码库已锁定") -> None:
        """Lock the vault, wipe copied secrets and defer the lock-screen choreography."""
        if not self.vault.is_unlocked or self._locking:
            return
        self._locking = True
        self._session_seq += 1
        seq = self._session_seq
        debug_log.log("AUTH", "lock_start", seq=seq, reason=reason)
        try:
            win32.set_capture_protection(self._hwnd(), False)
            self.clipboard_guard.clear_now()
            if self.shell is not None:
                self.settings.last_page = self.shell.current or "generator"
                self.settings.save()
            self.vault.lock()
            self.tray.refresh(locked=True)
            if self.notice_island.winfo_ismapped():
                self.notice_island.hide()
        except Exception:
            self._locking = False
            debug_log.log_exception("App.lock")
            raise

        # Defer UI choreography out of the triggering click/key handler
        # so the originating CTkButton/AnimatedButton finishes its event cleanly.
        self.after(0, lambda s=seq, r=reason: self._finish_lock_ui(s, r))

    def _finish_lock_ui(self, seq: int, reason: str) -> None:
        """Run the deferred lock transition once the triggering handler has returned."""
        if not self.winfo_exists() or seq != self._session_seq:
            self._locking = False
            return
        t0 = time.perf_counter()
        try:
            self._destroy_transient_dialogs()
            if not self.is_shown() or self.shell is None:
                self._lock_while_hidden(seq, reason, t0)
                return

            self._animate_lock_transition(seq, reason, t0)
        except Exception:
            self._locking = False
            debug_log.log_exception("App._finish_lock_ui")
            traceback.print_exc()

    def _destroy_transient_dialogs(self) -> None:
        """Destroy every open modal toplevel so no dialog outlives the lock."""
        for w in list(self.winfo_children()):
            if isinstance(w, tk.Toplevel):
                try:
                    cancel_subtree(w)
                    w.destroy()
                except Exception:
                    pass
        self._hidden_dialogs.clear()

    def _lock_while_hidden(self, seq: int, reason: str, t0: float) -> None:
        """Mount the lock screen directly when the window is hidden or has no shell."""
        self._show_lock_screen(start_hidden_below=False)
        self.update_idletasks()
        self._render_lock_screen_bg()
        self.toast.show(reason, "info")
        self._locking = False
        debug_log.log("AUTH", "lock_done_hidden", seq=seq,
                      elapsed_ms=(time.perf_counter() - t0) * 1000.0)

    def _animate_lock_transition(self, seq: int, reason: str, t0: float) -> None:
        """Fade the shell out, breathe briefly, then glide the lock card up from the bottom."""

        def mount_lock_from_bottom():
            try:
                if not self.winfo_exists() or seq != self._session_seq:
                    return
                self._show_lock_screen(start_hidden_below=True)
                self.update_idletasks()
                if self.lock_screen is not None and self.lock_screen.winfo_exists():
                    self.lock_screen._render_bg()
                    self.lock_screen.animate_in()
                self.toast.show(reason, "info")
                debug_log.log("AUTH", "lock_done", seq=seq,
                              elapsed_ms=(time.perf_counter() - t0) * 1000.0)
            except Exception:
                debug_log.log_exception("App.mount_lock_from_bottom")
                traceback.print_exc()
            finally:
                self._locking = False

        # Phase 1: sidebar slides back left & page cards fade out -> pure clean wallpaper
        # Phase 2: brief 35ms breath with no widgets -> lock card glides straight up from bottom
        self.shell.animate_out(lambda: self.after(LOCK_BREATH_MS, mount_lock_from_bottom))

    def _tray_lock_toggle(self) -> None:
        """Toggle lock/unlock from the tray menu."""
        if self.vault.is_unlocked:
            self.lock()
        else:
            self.show_window()

    def vault_changed(self) -> None:
        """Notify the shell that the vault contents changed."""
        if self.shell is not None:
            self.shell.vault_changed()

    def open_page(self, key: str) -> None:
        """Reveal the window and navigate the shell to `key` when it is usable."""
        self.show_window()
        if self._shell_available():
            self.shell.navigate(key)

    def quick_generate(self) -> None:
        """Generate a strong password from the tray and copy it through the clipboard guard."""
        pw = generate_password(PasswordOptions(
            length=max(self.settings.gen_length, QUICK_GEN_MIN_LENGTH), upper=True, lower=True, digits=True,
            symbols=self.settings.gen_symbols, exclude_ambiguous=self.settings.gen_exclude_ambiguous))
        self.clipboard_guard.copy(pw, "强密码")
        secs = self.settings.clipboard_clear_seconds
        if not self._visible_flag:
            self.tray.notify(f"已生成 {len(pw)} 位强密码并复制到剪贴板" + (f"，{secs} 秒后自动清除" if secs else ""))

    # ── window visibility ─────────────────────────────────────────
    def _hwnd(self) -> int:
        """Return the native window handle of this toplevel."""
        return win32.toplevel_hwnd(self)

    def is_shown(self) -> bool:
        """True when the window is visible, not withdrawn and not minimized."""
        return (
            self._visible_flag
            and self.state() not in ("withdrawn", "iconic")
            and not win32.is_iconic(self._hwnd())
        )

    def toggle_from_hotkey(self) -> None:
        """Hide when the hotkey is pressed on an already focused window, else show."""
        if self.is_shown() and win32.is_app_foreground():
            self.hide_window()
        else:
            self.show_window()

    def toggle_from_tray(self) -> None:
        """Toggle visibility from the tray icon."""
        if self.is_shown():
            self.hide_window()
        else:
            self.show_window()

    def toggle_window(self) -> None:
        """Backwards-compatible alias of the hotkey toggle."""
        self.toggle_from_hotkey()

    def show_window(self) -> None:
        """Restore the borderless window, its hidden dialogs and input focus."""
        hwnd = self._hwnd()
        was_withdrawn = self.state() == "withdrawn"
        if was_withdrawn:
            self.deiconify()
            self.state("normal")
            self.update_idletasks()
            win32.apply_borderless_window(hwnd)
        elif win32.IS_WINDOWS:
            win32.show_window(hwnd)
        else:
            self.deiconify()
            self.state("normal")
        self._visible_flag = True
        for d in self._hidden_dialogs:
            try:
                d.deiconify()
            except Exception:
                pass
        self._hidden_dialogs.clear()
        if win32.IS_WINDOWS:
            win32.bring_to_front(hwnd)
        else:
            self.lift()
        self.focus_force()
        self.after(FOCUS_DELAY_MS, self._focus_default)
        self.tray.refresh()

    def hide_window(self) -> None:
        """Withdraw the window and any open dialogs, optionally locking the vault."""
        for w in self.winfo_children():
            if isinstance(w, tk.Toplevel) and w.winfo_viewable():
                w.withdraw()
                self._hidden_dialogs.append(w)
        if win32.IS_WINDOWS:
            win32.hide_window(self._hwnd())
        else:
            self.withdraw()
        self._visible_flag = False
        self.tray.refresh()
        if self.settings.lock_on_hide:
            self.lock()
        if not self.settings.tray_notified:
            self.settings.tray_notified = True
            self.settings.save()
            hk = self.hotkey.active_spec
            self.tray.notify(f"SecurePassGen 仍在后台运行。{('按 ' + hk + ' 或') if hk else ''}单击托盘图标即可唤出。")

    def _focus_default(self) -> None:
        """Hand input focus to the lock screen or the shell's default widget."""
        if not self.winfo_exists():
            return
        try:
            if self.lock_screen is not None and self.lock_screen.winfo_exists():
                self.lock_screen.focus_input()
            elif self.shell is not None and self.shell.winfo_exists() and self.vault.is_unlocked:
                self.shell.focus_default()
        except tk.TclError:
            pass

    def on_close_request(self) -> None:
        """Hide to tray or quit, depending on the close-to-tray setting."""
        if self.settings.close_to_tray:
            self.hide_window()
        else:
            self.quit_app()

    def quit_app(self) -> None:
        """Persist settings, wipe secrets, stop tray/hotkey and tear the window down."""
        debug_log.log("APP", "quit_app")
        cancel_all()
        try:
            if self.state() == "normal":
                self.settings.window_geometry = self.geometry()
            if self.shell is not None:
                self.settings.last_page = self.shell.current or "generator"
            self.settings.save()
        except Exception:
            pass
        self.clipboard_guard.clear_now()
        self.hotkey.stop()
        self.tray.stop()
        self.instance.close()
        self.vault.lock()
        debug_log.shutdown()
        self.after(QUIT_DESTROY_DELAY_MS, self.destroy)

    # ── settings-driven behaviour ─────────────────────────────────
    def apply_hotkey(self, notify: bool = False) -> tuple[bool, str]:
        """(Re)register the global hotkey and refresh the tray/shell hints."""
        self.hotkey.stop()
        if not self.settings.hotkey_enabled:
            self.tray.refresh()
            if self.shell is not None:
                self.shell.refresh_hint()
            return True, "已禁用"
        ok, msg = self.hotkey.start(self.settings.hotkey)
        self.tray.refresh()
        if self.shell is not None:
            self.shell.refresh_hint()
        if not ok and notify:
            self.after(
                HOTKEY_ERROR_DELAY_MS,
                lambda: self.toast.show(f"全局快捷键不可用：{msg}", "warning", HOTKEY_ERROR_TOAST_MS),
            )
        return ok, msg

    def _on_external_appearance_change(self, mode_string: str) -> None:
        """Keep wallpapers, glass colorkeys & custom canvases synced when Windows flips system theme."""
        if self._setting_theme or not self.winfo_exists():
            return
        debug_log.log("THEME", "external_system_mode_change", mode=mode_string)
        self.after_idle(lambda: self.winfo_exists() and self._theme_changed(only_visible=True))

    def _resolve_target_dark(self, mode: str) -> bool:
        m = (mode or "dark").lower()
        if m == "dark":
            return True
        if m == "light":
            return False
        try:
            return bool(ctk.AppearanceModeTracker.detect_appearance_mode() == 1)
        except Exception:
            return is_dark()

    def _collect_visible_morph_targets(self):
        """Collect only currently visible widgets so color morphing stays smooth & fast."""
        roots, wallpapers = self._collect_morph_roots()

        drawables = []
        scrollables = []
        traffic_lights = []
        seen: set[int] = set()

        def walk(w):
            wid = id(w)
            if wid in seen:
                return
            seen.add(wid)
            self._classify_morph_widget(w, drawables, scrollables, traffic_lights)
            try:
                children = w.winfo_children()
            except Exception:
                return
            for c in children:
                walk(c)

        for r in roots:
            walk(r)
        return wallpapers, drawables, scrollables, traffic_lights

    def _collect_morph_roots(self) -> tuple[list, list]:
        """Pick the root and wallpaper widgets of whichever screen is currently mounted."""
        roots: list = []
        wallpapers: list = []
        if self.lock_screen is not None and self.lock_screen.winfo_exists():
            roots.append(self.lock_screen)
            wallpapers.append(self.lock_screen)
        elif self.shell is not None and self.shell.winfo_exists():
            wallpapers.append(self.shell)
            roots.append(self.shell.sidebar)
            if hasattr(self.shell, "_sep") and self.shell._sep.winfo_exists():
                roots.append(self.shell._sep)
            cur_page = self._current_page()
            if cur_page is not None:
                roots.append(cur_page)
                wallpapers.append(cur_page)
        return roots, wallpapers

    @staticmethod
    def _classify_morph_widget(w, drawables: list, scrollables: list, traffic_lights: list) -> None:
        """Bucket a widget into the morph pass that knows how to repaint it."""
        if isinstance(w, WindowTrafficLights):
            traffic_lights.append(w)
        elif isinstance(w, ctk.CTkScrollableFrame):
            scrollables.append(w)
        elif hasattr(w, "_draw") and callable(w._draw):
            drawables.append(w)

    def _current_page(self):
        """Return the currently mounted shell page, or None when it is unavailable."""
        if self.shell is None or not self.shell.winfo_exists() or not self.shell.current:
            return None
        page = self.shell.pages.get(self.shell.current)
        if page is None or not page.winfo_exists():
            return None
        return page

    def _paint_morph_frame(self, dark_t: float, colorkey_dark: bool,
                           wallpapers, drawables, scrollables, traffic_lights) -> None:
        set_theme_morph(dark_t, colorkey_dark=colorkey_dark)
        self._paint_morph_background(pick(C["bg"]))
        for wp in wallpapers:
            if wp.winfo_exists():
                wp.render_blended_bg(dark_t)
        self._morph_scrollables(scrollables)
        self._morph_drawables(drawables)
        for tl in traffic_lights:
            if tl.winfo_exists():
                tl._on_theme()
        # Sync custom visible canvases (e.g. Health gauge / Entropy canvas / Treeview)
        self._sync_current_page_theme()
        self.update_idletasks()

    def _paint_morph_background(self, bg_hex: str) -> None:
        """Tint the window and the shell content host with the morphed background color."""
        try:
            tk.Tk.configure(self, bg=bg_hex)
        except Exception:
            pass
        if self.shell is not None and self.shell.winfo_exists():
            try:
                self.shell.content.configure(bg=bg_hex)
            except Exception:
                pass

    def _morph_scrollables(self, scrollables) -> None:
        """Re-tint every visible scrollable frame together with its canvas."""
        for sf in scrollables:
            if not sf.winfo_exists():
                continue
            try:
                pf = sf._parent_frame
                c_tok = pf.cget("bg_color") if pf.cget("fg_color") == "transparent" else pf.cget("fg_color")
                col = sf._apply_appearance_mode(c_tok)
                tk.Frame.configure(sf, bg=col)
                sf._parent_canvas.configure(bg=col)
            except Exception:
                pass

    def _morph_drawables(self, drawables) -> None:
        """Ask every visible custom-drawn widget to repaint at the morphed colors."""
        for w in drawables:
            if not w.winfo_exists():
                continue
            try:
                w._draw(no_color_updates=False)
            except TypeError:
                try:
                    w._draw()
                except Exception:
                    pass
            except Exception:
                pass

    def _sync_current_page_theme(self) -> None:
        """Let the current page re-apply custom colors (gauge, entropy canvas, treeview)."""
        cur_page = self._current_page()
        if cur_page is None:
            return
        if hasattr(cur_page, "_retheme"):
            try:
                cur_page._retheme()
            except Exception:
                pass
        if hasattr(cur_page, "tree"):
            try:
                style_ttk(self)
            except Exception:
                pass

    def _commit_appearance_mode(self, mode: str) -> None:
        """Push `mode` into CTk, initialising system tracking for the "system" mode."""
        ctk.set_appearance_mode(mode)
        if mode == "system":
            try:
                ctk.AppearanceModeTracker.init_appearance_mode()
            except Exception:
                pass

    def _apply_theme_now(self, mode: str) -> None:
        """Apply the theme immediately, without any color morph animation."""
        t0 = time.perf_counter()
        self._setting_theme = True
        set_theme_morph(None)
        try:
            self._commit_appearance_mode(mode)
            self._theme_changed(only_visible=True)
            self.update_idletasks()
        finally:
            self._setting_theme = False
            debug_log.log("THEME", "applied", mode=mode, is_dark=is_dark(),
                          elapsed_ms=(time.perf_counter() - t0) * 1000.0)

    def set_theme(self, mode: str) -> None:
        """Persist the requested theme, then morph or apply it right away."""
        self.settings.theme = mode
        self.settings.save()
        self._theme_seq += 1
        seq = self._theme_seq
        cancel_anim(self, "theme_morph")
        debug_log.log("THEME", "set_theme_request", mode=mode, seq=seq)

        # If window is hidden, apply directly without animation
        if not (self.is_shown() and self.state() == "normal"):
            self._apply_theme_now(mode)
            return

        cur_mt = get_theme_morph()
        start_dark = cur_mt if cur_mt is not None else (1.0 if is_dark() else 0.0)
        target_dark = 1.0 if self._resolve_target_dark(mode) else 0.0

        # No visual polarity change (e.g. "system" matches current polarity): just sync CTk state
        if abs(target_dark - start_dark) < THEME_POLARITY_EPSILON:
            self._apply_theme_now(mode)
            return

        self._run_theme_morph(mode, seq, start_dark, target_dark)

    def _run_theme_morph(self, mode: str, seq: int, start_dark: float, target_dark: float) -> None:
        """Morph every visible color in place, then commit the official CTk mode."""
        # Keep entire UI visible & smoothly morph all visible colors in-place (zero deletion/hiding!)
        t0 = time.perf_counter()
        colorkey_dark = is_dark()
        self._setting_theme = True
        wallpapers, drawables, scrollables, traffic_lights = self._collect_visible_morph_targets()

        def step_morph(p: float):
            if seq != self._theme_seq or not self.winfo_exists():
                return
            t = lerp(start_dark, target_dark, p)
            self._paint_morph_frame(t, colorkey_dark, wallpapers, drawables, scrollables, traffic_lights)

        def finish_morph():
            if seq != self._theme_seq or not self.winfo_exists():
                set_theme_morph(None)
                return
            try:
                # Commit official CTk mode now that every visible pixel already matches target colors
                set_theme_morph(None)
                self._commit_appearance_mode(mode)
                self._theme_changed(only_visible=True)
                self.update_idletasks()
            finally:
                self._setting_theme = False
                debug_log.log(
                    "THEME",
                    "applied",
                    mode=mode,
                    is_dark=is_dark(),
                    elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                )

        animate(
            self,
            "theme_morph",
            THEME_MORPH_MS,
            step_morph,
            easing="cubic_in_out",
            on_done=finish_morph,
            interval_ms=THEME_MORPH_INTERVAL_MS,
        )

    def is_glass_active(self) -> bool:
        """True when the translucent glass card effect is enabled."""
        return bool(self.settings.bg_enabled and self.settings.card_opacity < MAX_CARD_OPACITY_PCT)

    def target_card_alpha(self) -> int:
        """Card opacity percentage converted to a 0..255 layered-window alpha."""
        pct = max(MIN_CARD_OPACITY_PCT, min(MAX_CARD_OPACITY_PCT, int(self.settings.card_opacity)))
        return round(pct * ALPHA_PERCENT_SCALE)

    def glass_bg_color(self) -> tuple[str, str]:
        """Background color pair used by glass cards (colorkey pair while glass is active)."""
        if self.is_glass_active():
            return (win32.GLASS_COLORKEY_LIGHT_HEX, win32.GLASS_COLORKEY_HEX)
        return C["bg"]

    def glass_colorkey_hex(self) -> str:
        """Colorkey hex of the current appearance."""
        return win32.glass_colorkey(is_dark())[0]

    def glass_colorkey_ref(self) -> int:
        """Native colorkey reference of the current appearance."""
        return win32.glass_colorkey(is_dark())[1]

    def register_glass(self, widget: tk.Misc, page: tk.Misc | None = None) -> None:
        """Track `widget` as a glass card owned by `page` and apply the current glass style."""
        if all(w is not widget for w, _ in self._glass_widgets):
            self._glass_widgets.append((widget, page))
        self._apply_glass_to(widget)

        def _on_map(_e, w=widget, owner=page):
            try:
                if self._owner_is_parked(owner):
                    return
            except tk.TclError:
                return
            self._apply_glass_to(w)

        widget.bind("<Map>", _on_map, add="+")

    def _owner_is_parked(self, owner) -> bool:
        """True when a non-lock-screen owner sits offscreen, so its cards stay dirty."""
        if owner is None or owner is self.lock_screen:
            return False
        return owner.winfo_y() >= HIDDEN_Y_THRESHOLD

    def _apply_glass_to(self, widget: tk.Misc) -> None:
        """Apply the current glass background color and layered alpha to one card."""
        try:
            if not widget.winfo_exists():
                return
        except tk.TclError:
            return
        enabled = self.is_glass_active()
        alpha = self.target_card_alpha()
        target_bg = self.glass_bg_color()
        try:
            if widget.cget("bg_color") != target_bg:
                widget.configure(bg_color=target_bg)
        except Exception:
            pass
        win32.set_child_glass(widget.winfo_id(), alpha, enabled=enabled, colorkey_ref=self.glass_colorkey_ref())

    def _refresh_glass_widgets(self, only_visible: bool = False) -> None:
        """Re-apply glass to live cards, deferring cards whose owner is parked offscreen."""
        alive = []
        for w, owner in self._glass_widgets:
            try:
                if not w.winfo_exists():
                    continue
                alive.append((w, owner))
                if only_visible:
                    try:
                        if self._owner_is_parked(owner):
                            owner._glass_dirty = True
                            continue
                    except tk.TclError:
                        continue
                self._apply_glass_to(w)
            except tk.TclError:
                pass
        self._glass_widgets = alive

    def set_page_cards_alpha(self, page: tk.Misc, alpha: int, force_layered: bool = False) -> None:
        """Adjust hardware-composited opacity of all registered cards on `page` for smooth fade-in/out."""
        a = max(0, min(MAX_LAYERED_ALPHA, int(alpha)))
        colorkey = self.glass_colorkey_ref()
        use_glass = self.is_glass_active() or force_layered
        for w, owner in list(self._glass_widgets):
            if owner is not page:
                continue
            try:
                if w.winfo_exists():
                    win32.set_child_glass(w.winfo_id(), a, enabled=use_glass, colorkey_ref=colorkey)
            except tk.TclError:
                pass

    def refresh_page_glass(self, page: tk.Misc) -> None:
        """Re-apply glass to every card registered for `page` and clear its dirty flag."""
        for w, owner in list(self._glass_widgets):
            if owner is page:
                self._apply_glass_to(w)
        try:
            page._glass_dirty = False
        except Exception:
            pass

    def refresh_backdrop(self, clear_source: bool = True) -> None:
        """Invalidate the wallpaper cache and repaint every screen plus its glass cards."""
        self.backdrop.invalidate(clear_source=clear_source)
        if self.lock_screen is not None:
            self.lock_screen.refresh_backdrop()
        if self.shell is not None:
            self.shell.refresh_backdrop()
        self._refresh_glass_widgets(only_visible=True)

    def on_theme_change(self, fn: Callable[[], None]) -> None:
        """Register a callback invoked whenever the theme changes."""
        self._theme_listeners.append(fn)

    def _theme_changed(self, only_visible: bool = False) -> None:
        """Notify live theme listeners, then refresh ttk styles and glass cards."""
        style_ttk(self)
        alive = []
        for fn in list(self._theme_listeners):
            try:
                owner = getattr(fn, "__self__", None)
                if owner is not None and isinstance(owner, tk.Misc) and not owner.winfo_exists():
                    continue
                fn()
                alive.append(fn)
            except tk.TclError:
                pass
        self._theme_listeners = alive
        self._refresh_glass_widgets(only_visible=only_visible)

    def _auto_lock_tick(self) -> None:
        """Poll user idleness and lock the vault once the auto-lock timeout is reached."""
        try:
            mins = self.settings.auto_lock_minutes
            if self.vault.is_unlocked and mins > 0 and win32.idle_seconds() >= mins * SECONDS_PER_MINUTE:
                self.lock(f"闲置 {mins} 分钟，已自动锁定")
        finally:
            self.after(AUTO_LOCK_TICK_MS, self._auto_lock_tick)

    def _shell_available(self) -> bool:
        """True when the shell is mounted and the vault is unlocked (no lock screen on top)."""
        return self.shell is not None and self.vault.is_unlocked and self.lock_screen is None

    def _shell_accepts_shortcut(self, event: tk.Event) -> bool:
        """True when the shell is usable and the key event came from this very window."""
        return self._shell_available() and event.widget.winfo_toplevel() is self

    def _dispatch_shortcut(self, event: tk.Event, action: str) -> None:
        """Forward a shortcut action to the current page when the shell can handle it."""
        if self._shell_accepts_shortcut(event):
            self.shell.dispatch_shortcut(action)

    def _bind_shortcuts(self) -> None:
        """Bind Ctrl+L lock, Ctrl+1..9 page switches and the Ctrl+G/C/F/N action shortcuts."""
        for seq in LOCK_SEQUENCES:
            self.bind_all(seq, lambda _e: self.lock())
        for index, key in enumerate(PAGE_SHORTCUT_KEYS, start=1):
            self.bind_all(f"<Control-Key-{index}>", self._make_page_binding(key))
        for action, sequences in ACTION_SHORTCUTS.items():
            for seq in sequences:
                self.bind_all(seq, lambda e, a=action: self._dispatch_shortcut(e, a))

    def _make_page_binding(self, key: str) -> Callable[[tk.Event], None]:
        """Build the Ctrl+<n> handler that switches the shell to `key`."""
        def _switch_page(event: tk.Event) -> None:
            if self._shell_accepts_shortcut(event):
                self.shell.navigate(key)

        return _switch_page

    def _tray_image(self) -> Image.Image:
        """Load the tray icon, falling back to the app accent color on any failure."""
        try:
            img = Image.open(self.icon_file)
            img.size  # noqa: B018 - force load
            return img.copy().convert("RGBA").resize((TRAY_ICON_PX, TRAY_ICON_PX), Image.LANCZOS)
        except Exception:
            return Image.new("RGBA", (TRAY_ICON_PX, TRAY_ICON_PX), (99, 102, 241, 255))

