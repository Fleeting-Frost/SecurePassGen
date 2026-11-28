"""Modal dialogs — unified borderless window ecosystem with red & yellow traffic light dots."""

from __future__ import annotations

import time
from tkinter import filedialog

import customtkinter as ctk

from ..core import debug_log, recovery
from ..core.crypto import InvalidPassword
from ..core.generator import PasswordOptions, generate_password
from ..core.strength import evaluate
from ..platform import win32
from .animator import animate, cancel_subtree
from .theme import C, f, mono
from .widgets import (
    PasswordField,
    StrengthMeter,
    WindowTrafficLights,
    button,
    checkbox,
    entry,
    label,
    segmented,
)

# ── Window layout & timing ──────────────────────────────────────────────────
DEFAULT_DIALOG_WIDTH = 480
BODY_PADDING_X = 24
BODY_PADDING_TOP = 10
BODY_PADDING_BOTTOM = 20
CHROME_CORNER_RADIUS = 12
CHROME_PADDING_X = 16
CHROME_PADDING_TOP = 12
BORDERLESS_APPLY_DELAY_MS = 20
ICON_APPLY_DELAY_MS = 250  # CTkToplevel overrides the icon shortly after creation
FADE_IN_DURATION_MS = 140
MIN_PRESENT_HEIGHT = 400
SCREEN_HEIGHT_MARGIN = 80

# ── Footer / action buttons ─────────────────────────────────────────────────
FOOTER_OK_WIDTH = 110
FOOTER_CANCEL_WIDTH = 90
FOOTER_TOP_PADDING = 18
FOOTER_BUTTON_GAP = 8
MESSAGE_OK_WIDTH = 104

# ── Shared formatting ───────────────────────────────────────────────────────
TIMESTAMP_FORMAT = "%Y-%m-%d %H:%M"
TIMESTAMP_COLUMN_WIDTH = 120
MASK_MAX_CHARS = 16

# ── Security policy ─────────────────────────────────────────────────────────
MASTER_PASSWORD_MIN_LENGTH = 8
WEAK_STRENGTH_LEVEL = 2
GENERATOR_DEFAULT_LENGTH = 20
DEBUG_WAIT_SECONDS = 5
DEBUG_OK_WIDTH = 196
TICK_INTERVAL_MS = 1000
CAPTURE_PROTECT_REAPPLY_MS = 120
HISTORY_ACTION_WIDTH = 56
HISTORY_ACTION_HEIGHT = 28


def field_label(master, text):
    """Render a small left-aligned caption above a form field."""
    label(master, text, 12, "text2").pack(anchor="w", pady=(10, 4))


def _format_timestamp(epoch: float) -> str:
    """Format an epoch timestamp as ``YYYY-MM-DD HH:MM`` in local time."""
    return time.strftime(TIMESTAMP_FORMAT, time.localtime(epoch))


def _mask_password(password: str) -> str:
    """Return the bullet mask used to hide a password inside a list row."""
    return "•" * min(len(password), MASK_MAX_CHARS)


def _action_row(
    parent,
    ok_text: str,
    ok_command=None,
    cancel_text: str | None = None,
    cancel_command=None,
    kind: str = "primary",
    ok_width: int = FOOTER_OK_WIDTH,
    cancel_width: int = FOOTER_CANCEL_WIDTH,
    top_padding: int = FOOTER_TOP_PADDING,
) -> tuple[ctk.CTkFrame, ctk.CTkButton]:
    """Build the shared right-aligned OK/cancel button row of modal dialogs."""
    row = ctk.CTkFrame(parent, fg_color="transparent")
    row.pack(fill="x", pady=(top_padding, 0))
    ok_btn = button(row, ok_text, ok_command, kind, width=ok_width)
    ok_btn.pack(side="right")
    if cancel_text is not None:
        button(row, cancel_text, cancel_command, "secondary", width=cancel_width).pack(
            side="right", padx=(0, FOOTER_BUTTON_GAP)
        )
    return row, ok_btn


def _master_password_error(pw1: str, pw2: str, short_msg: str, mismatch_msg: str) -> str | None:
    """Validate a new master password pair, returning the error text or ``None``."""
    if len(pw1) < MASTER_PASSWORD_MIN_LENGTH:
        return short_msg
    if pw1 != pw2:
        return mismatch_msg
    return None


def _weak_master_confirmed(app, parent, password: str) -> bool:
    """Return ``True`` when a weak new master password is explicitly accepted."""
    if evaluate(password).level >= WEAK_STRENGTH_LEVEL:
        return True
    return ask_yes_no(app, "弱主密码", "新主密码强度较弱，确定继续？", parent=parent)


class Dialog(ctk.CTkToplevel):
    """Borderless modal dialog matching the main window's red & yellow traffic-light design."""

    def __init__(self, app, title: str, width: int = DEFAULT_DIALOG_WIDTH, height: int | None = None):
        super().__init__(app)
        self.app = app
        self.result = None
        self._drag_state: tuple[int, int, int, int, int, int] | None = None
        self._prev_grab = None
        self.title(title)
        self.configure(fg_color=C["bg"])
        self.resizable(False, False)
        self.overrideredirect(True)
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        self.bind("<Escape>", lambda e: self.cancel())

        self._build_chrome()
        self._build_header(title)
        self.body = ctk.CTkFrame(self.chrome, fg_color="transparent")
        self.body.pack(
            fill="both",
            expand=True,
            padx=BODY_PADDING_X,
            pady=(BODY_PADDING_TOP, BODY_PADDING_BOTTOM),
        )

        for w in (self.chrome, self.header_bar, self.header_title, self.body):
            self.bind_dialog_drag(w)

        self._dlg_w, self._dlg_h = width, height
        self.after(BORDERLESS_APPLY_DELAY_MS, self._apply_borderless)
        self.after(ICON_APPLY_DELAY_MS, self._set_icon)  # CTkToplevel overrides the icon shortly after creation

    def _build_chrome(self) -> None:
        """Create the outer chrome frame holding header and body."""
        self.chrome = ctk.CTkFrame(
            self,
            fg_color=C["bg"],
            corner_radius=CHROME_CORNER_RADIUS,
            border_width=1,
            border_color=("#CBD5E1", "#334460"),
        )
        self.chrome.pack(fill="both", expand=True)

    def _build_header(self, title: str) -> None:
        """Create the draggable header with traffic lights and window title."""
        self.header_bar = ctk.CTkFrame(self.chrome, fg_color="transparent")
        self.header_bar.pack(fill="x", padx=CHROME_PADDING_X, pady=(CHROME_PADDING_TOP, 0))
        self.traffic_lights = WindowTrafficLights(
            self.header_bar,
            self.app,
            bg_color=C["bg"],
            on_close=self.cancel,
            on_minimize=self.minimize_dialog,
        )
        self.traffic_lights.pack(side="left")
        self.header_title = label(self.header_bar, title, 11, "text3")
        self.header_title.pack(side="left", padx=(10, 0))

    def _hwnd(self) -> int:
        return win32.toplevel_hwnd(self)

    def _apply_borderless(self) -> None:
        if not self.winfo_exists():
            return
        try:
            win32.apply_borderless_window(self._hwnd())
        except Exception:
            pass

    def _set_icon(self):
        try:
            self.iconbitmap(self.app.icon_file)
        except Exception:
            pass

    def minimize_dialog(self) -> None:
        try:
            win32.minimize_window(self._hwnd())
        except Exception:
            pass

    def bind_dialog_drag(self, widget) -> None:
        widget.bind("<ButtonPress-1>", self._on_dlg_drag_start, add="+")
        widget.bind("<B1-Motion>", self._on_dlg_drag_motion, add="+")
        widget.bind("<ButtonRelease-1>", self._on_dlg_drag_end, add="+")

    def _on_dlg_drag_start(self, ev) -> None:
        hwnd = self._hwnd()
        cur = win32.get_cursor_pos()
        pos = win32.get_window_pos(hwnd)
        if cur is None:
            cur = (int(getattr(ev, "x_root", 0)), int(getattr(ev, "y_root", 0)))
        if pos is None:
            pos = (self.winfo_x(), self.winfo_y())
        self._drag_state = (cur[0], cur[1], pos[0], pos[1], pos[0], pos[1])

    def _on_dlg_drag_motion(self, ev) -> None:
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

    def _on_dlg_drag_end(self, _ev=None) -> None:
        self._drag_state = None

    def present(self):
        """Center over the parent window, grab input and fade the dialog in."""
        debug_log.log("DIALOG", "open", cls=type(self).__name__, title=self.title())
        try:
            self.attributes("-alpha", 0.0)
        except Exception:
            pass
        self.update_idletasks()
        self._center_on_parent()
        self._apply_borderless()
        self.lift()
        self.focus_force()
        self._grab_input()
        self._fade_in()
        return self

    def _center_on_parent(self) -> None:
        """Place the dialog centered above its parent, clamped to the screen."""
        w = self._dlg_w
        h = self._dlg_h or self.winfo_reqheight()
        sc = ctk.ScalingTracker.get_window_scaling(self) if hasattr(ctk, "ScalingTracker") else 1.0
        h_logical = int(h / sc) if not self._dlg_h else h
        max_h = max(MIN_PRESENT_HEIGHT, int(self.winfo_screenheight() / sc) - SCREEN_HEIGHT_MARGIN)
        h_logical = min(h_logical, max_h)
        px = self.app.winfo_rootx() + (self.app.winfo_width() - int(w * sc)) // 2
        py = self.app.winfo_rooty() + (self.app.winfo_height() - int(h_logical * sc)) // 2
        self.geometry(f"{w}x{h_logical}+{max(px, 0)}+{max(py, 0)}")

    def _grab_input(self) -> None:
        """Take the modal input grab, remembering any previously grabbed window."""
        try:
            cur_grab = self.grab_current()
            if cur_grab is not None and cur_grab is not self:
                self._prev_grab = cur_grab
            self.grab_set()
        except Exception:
            pass

    def _fade_in(self) -> None:
        def step_alpha(p: float):
            try:
                self.attributes("-alpha", p)
            except Exception:
                pass

        animate(self, "dlg_in", FADE_IN_DURATION_MS, step_alpha, easing="cubic_out")

    def cancel(self):
        self.result = None
        self.close()

    def close(self):
        debug_log.log("DIALOG", "close", cls=type(self).__name__, accepted=self.result is not None)
        cancel_subtree(self)
        prev = self._prev_grab
        self._prev_grab = None
        try:
            self.grab_release()
        except Exception:
            pass
        self.destroy()
        if prev is not None:
            try:
                if prev.winfo_exists():
                    prev.lift()
                    prev.focus_force()
                    prev.grab_set()
            except Exception:
                pass

    def footer(self, ok_text="保存", ok=None, cancel_text="取消", kind="primary"):
        """Create the standard OK/cancel footer row and return it."""
        row, self.ok_btn = _action_row(self.body, ok_text, ok, cancel_text, self.cancel, kind)
        return row


class MessageDialog(Dialog):
    """Borderless message / confirmation dialog replacing native OS messageboxes."""

    _ICONS = {
        "question": ("❓", "primary"),
        "warning": ("⚠️", "warning"),
        "error": ("⛔", "danger"),
        "info": ("ℹ️", "primary"),
    }

    def __init__(
        self,
        app,
        title: str,
        message: str,
        mode: str = "info",
        ok_text: str = "确定",
        cancel_text: str | None = None,
        kind: str = "primary",
    ):
        super().__init__(app, title, width=440)
        self._build_message(title, message, mode)
        _, self.ok_btn = _action_row(
            self.body, ok_text, self._ok, cancel_text, self.cancel, kind, ok_width=MESSAGE_OK_WIDTH
        )
        self.bind("<Return>", lambda _e: self._ok())
        self.present()

    def _build_message(self, title: str, message: str, mode: str) -> None:
        """Render the icon title, wrapped message text and their drag bindings."""
        icon_txt, color_key = self._ICONS.get(mode, ("ℹ️", "primary"))
        b = self.body
        t_lbl = label(b, f"{icon_txt}  {title}", 17, color_key if mode in ("error", "warning") else "text",
                      weight="bold", anchor="w")
        t_lbl.pack(anchor="w")
        m_lbl = label(b, message, 12, "text2", wraplength=390, justify="left", anchor="w")
        m_lbl.pack(anchor="w", pady=(10, 4))
        self.bind_dialog_drag(t_lbl)
        self.bind_dialog_drag(m_lbl)

    def _ok(self):
        self.result = True
        self.close()


def ask_yes_no(app, title: str, message: str, ok_text: str = "确定", cancel_text: str = "取消",
               kind: str = "primary", parent=None) -> bool:
    """Ask a yes/no question and block until the user answers."""
    _ = parent
    d = MessageDialog(app, title, message, mode="question", ok_text=ok_text, cancel_text=cancel_text, kind=kind)
    app.wait_window(d)
    return bool(d.result)


def show_error(app, title: str, message: str, parent=None) -> None:
    """Show a modal error message."""
    _ = parent
    d = MessageDialog(app, title, str(message), mode="error", ok_text="知道了", cancel_text=None, kind="danger")
    app.wait_window(d)


def show_warning(app, title: str, message: str, parent=None) -> None:
    """Show a modal warning message."""
    _ = parent
    d = MessageDialog(app, title, str(message), mode="warning", ok_text="确定", cancel_text=None, kind="primary")
    app.wait_window(d)


# ═══════════════════════════ Entry editor ═══════════════════════════
class EntryDialog(Dialog):
    """Modal form for creating or editing a single vault entry."""

    def __init__(self, app, entry_obj=None, password: str = "", on_saved=None):
        super().__init__(app, "编辑密码" if entry_obj else "新增密码", width=520)
        self.entry_obj = entry_obj
        self.on_saved = on_saved
        self._build_form()
        self._fill_initial_values(password)
        self.bind("<Return>", lambda ev: None if ev.widget.winfo_class() == "Text" else self._save())
        self.present()
        self.title_e.focus_set()

    def _build_form(self) -> None:
        """Build every input row of the entry editor."""
        e = self.entry_obj
        b = self.body

        label(b, "✏️  编辑密码" if e else "➕  新增密码", 18, weight="bold").pack(anchor="w")

        field_label(b, "标题 *")
        self.title_e = entry(b, "例如：GitHub / 工商银行")
        self.title_e.pack(fill="x")

        self._build_user_category_row()
        self._build_password_row()
        self._build_notes_block()

        self.fav = ctk.BooleanVar(value=bool(e and e.favorite))
        checkbox(b, "⭐ 收藏", self.fav).pack(anchor="w", pady=(10, 0))

        self.footer("保存", self._save)

    def _build_user_category_row(self) -> None:
        """Build the side-by-side username / category inputs."""
        b = self.body
        row = ctk.CTkFrame(b, fg_color="transparent")
        row.pack(fill="x")
        left = ctk.CTkFrame(row, fg_color="transparent")
        left.pack(side="left", fill="x", expand=True, padx=(0, 6))
        right = ctk.CTkFrame(row, fg_color="transparent")
        right.pack(side="left", fill="x", expand=True, padx=(6, 0))
        field_label(left, "用户名 / 邮箱")
        self.user_e = entry(left, "账号")
        self.user_e.pack(fill="x")
        field_label(right, "分类")
        self.cat = ctk.CTkComboBox(right, values=self.app.vault.categories(), height=38, corner_radius=8, font=f(12),
                                   dropdown_font=f(12), border_color=C["border"], fg_color=C["input"],
                                   button_color=C["card2"], button_hover_color=C["hover"], text_color=C["text"],
                                   dropdown_fg_color=C["card"], dropdown_text_color=C["text"],
                                   dropdown_hover_color=C["hover"])
        self.cat.pack(fill="x")

    def _build_password_row(self) -> None:
        """Build the password field with its generator button and strength meter."""
        b = self.body
        field_label(b, "密码 *")
        prow = ctk.CTkFrame(b, fg_color="transparent")
        prow.pack(fill="x")
        self.pw = PasswordField(prow, on_change=self._on_pw, masked=bool(self.entry_obj))
        self.pw.pack(side="left", fill="x", expand=True)
        button(prow, "⚡ 生成", self._generate, "secondary", width=80, height=38).pack(side="left", padx=(6, 0))
        self.meter = StrengthMeter(b, compact=True)
        self.meter.pack(fill="x", pady=(8, 0))

    def _build_notes_block(self) -> None:
        """Build the URL and free-form notes inputs."""
        b = self.body
        field_label(b, "网址")
        self.url_e = entry(b, "https://")
        self.url_e.pack(fill="x")

        field_label(b, "备注")
        self.notes = ctk.CTkTextbox(b, height=70, corner_radius=8, border_width=1, border_color=C["border"],
                                    fg_color=C["input"], text_color=C["text"], font=f(12))
        self.notes.pack(fill="x")

    def _fill_initial_values(self, password: str) -> None:
        """Populate the form from the edited entry, or seed a new entry."""
        e = self.entry_obj
        if e:
            self.title_e.insert(0, e.title)
            self.user_e.insert(0, e.username)
            self.pw.set(e.password)
            self.url_e.insert(0, e.url)
            self.notes.insert("1.0", e.notes)
            self.cat.set(e.category)
        else:
            self.cat.set("默认")
            self.pw.set(password)

    def _on_pw(self, value):
        self.meter.set(value)

    def _generate(self):
        self.pw.set(generate_password(PasswordOptions(length=GENERATOR_DEFAULT_LENGTH)))
        if self.pw._masked:
            self.pw.toggle()

    def _save(self):
        values, error = self._collect_values()
        if error is not None:
            show_warning(self.app, "提示", error, parent=self)
            return
        try:
            if self.entry_obj:
                saved = self.app.vault.update(self.entry_obj.id, **values)
            else:
                saved = self.app.vault.add(**values)
        except Exception as exc:
            show_error(self.app, "保存失败", str(exc), parent=self)
            return
        self.close()
        self.app.vault_changed()
        self.app.toast.show(f"已保存「{saved.title}」", "success")
        if self.on_saved:
            self.on_saved(saved)

    def _collect_values(self) -> tuple[dict, str | None]:
        """Read the form into vault values, returning ``(values, error_message)``."""
        title = self.title_e.get().strip()
        url = self.url_e.get().strip()
        pwd = self.pw.get()
        if not title and url:
            from ..core.vault import host_of
            title = host_of(url)
        if not title:
            return {}, "请填写标题"
        if not pwd:
            return {}, "密码不能为空"
        values = dict(title=title, username=self.user_e.get(), password=pwd, url=url,
                      category=self.cat.get().strip() or "默认", notes=self.notes.get("1.0", "end-1c"),
                      favorite=self.fav.get())
        return values, None


# ═══════════════════════════ Ask password ═══════════════════════════
class AskPasswordDialog(Dialog):
    """Modal prompt asking the user for a single password value."""

    def __init__(self, app, title: str, prompt: str, ok_text="确定", kind="primary"):
        super().__init__(app, title, width=420)
        label(self.body, title, 16, weight="bold").pack(anchor="w")
        label(self.body, prompt, 12, "text2", wraplength=360, justify="left").pack(anchor="w", pady=(6, 10))
        self.pw = PasswordField(self.body)
        self.pw.pack(fill="x")
        self.footer(ok_text, self._ok, kind=kind)
        self.bind("<Return>", lambda e: self._ok())
        self.present()
        self.pw.focus()

    def _ok(self):
        self.result = self.pw.get()
        self.close()

    @classmethod
    def ask(cls, app, title, prompt, **kw) -> str | None:
        """Show the prompt modally and return the entered password or ``None``."""
        d = cls(app, title, prompt, **kw)
        app.wait_window(d)
        return d.result


# ═══════════════════════════ Change master password ═══════════════════════
class ChangeMasterDialog(Dialog):
    """Modal form changing the master password and re-encrypting the vault."""

    def __init__(self, app):
        super().__init__(app, "修改主密码", width=460)
        self._build_form()
        self.present()
        self.old.focus()

    def _build_form(self) -> None:
        """Build the old/new/confirm password rows and the footer."""
        b = self.body
        label(b, "🔑  修改主密码", 18, weight="bold").pack(anchor="w")
        label(b, "修改后密码库将使用新主密码重新加密。请务必牢记，主密码无法找回。", 12, "text2",
              wraplength=400, justify="left").pack(anchor="w", pady=(6, 0))
        field_label(b, "当前主密码")
        self.old = PasswordField(b)
        self.old.pack(fill="x")
        self.new = self._new_password_field(b, "新主密码")
        self.meter = StrengthMeter(b, compact=True)
        self.meter.pack(fill="x", pady=(6, 0))
        field_label(b, "确认新主密码")
        self.new2 = PasswordField(b)
        self.new2.pack(fill="x")
        self.err = label(b, "", 12, "danger")
        self.err.pack(anchor="w", pady=(8, 0))
        self.footer("修改", self._ok)
        self.bind("<Return>", lambda e: self._ok())

    def _new_password_field(self, parent, caption: str, placeholder: str = "") -> PasswordField:
        """Add a labelled password field wired to the shared strength meter."""
        field_label(parent, caption)
        pw = PasswordField(parent, placeholder, on_change=lambda v: self.meter.set(v))
        pw.pack(fill="x")
        return pw

    def _ok(self):
        old, new, new2 = self.old.get(), self.new.get(), self.new2.get()
        error = _master_password_error(new, new2, "新主密码至少 8 位", "两次输入的新密码不一致")
        if error is not None:
            self.err.configure(text=error)
            return
        if not _weak_master_confirmed(self.app, self, new):
            return
        self.ok_btn.configure(state="disabled", text="处理中…")
        self.app.run_bg(lambda: self.app.vault.change_master(old, new), self._on_done, self._on_fail)

    def _on_done(self, _):
        self.close()
        self.app.toast.show("主密码已修改", "success")

    def _on_fail(self, exc):
        self.ok_btn.configure(state="normal", text="修改")
        self.err.configure(text="当前主密码错误" if isinstance(exc, InvalidPassword) else str(exc))


# ═══════════════════════════ Password history ═══════════════════════════
class HistoryDialog(Dialog):
    """List previously replaced passwords with copy and reveal actions."""

    def __init__(self, app, entry_obj):
        super().__init__(app, "历史密码", width=520, height=420)
        b = self.body
        label(b, f"🕘  「{entry_obj.display_title}」的历史密码", 16, weight="bold").pack(anchor="w")
        label(b, "每次修改密码时自动保留旧密码（最多 10 条），可用于回滚。", 11, "text3").pack(anchor="w", pady=(4, 10))
        sf = ctk.CTkScrollableFrame(b, fg_color=C["card"], corner_radius=10)
        sf.pack(fill="both", expand=True)
        if not entry_obj.history:
            label(sf, "暂无历史记录", 12, "text3").pack(pady=40)
        for h in entry_obj.history:
            self._add_history_row(sf, app, h)
        _action_row(b, "关闭", self.cancel, kind="secondary", ok_width=FOOTER_CANCEL_WIDTH, top_padding=12)
        self.present()

    def _add_history_row(self, master, app, item: dict) -> None:
        """Append one history row: timestamp, masked password, copy & reveal actions."""
        row = ctk.CTkFrame(master, fg_color="transparent")
        row.pack(fill="x", pady=3, padx=4)
        ts = _format_timestamp(item.get("replaced_at", 0))
        label(row, ts, 11, "text3", width=TIMESTAMP_COLUMN_WIDTH, anchor="w").pack(side="left")
        pw = item.get("password", "")
        masked = ctk.StringVar(value=_mask_password(pw))
        ctk.CTkLabel(row, textvariable=masked, font=mono(12), text_color=C["text"], anchor="w").pack(
            side="left", fill="x", expand=True)
        button(row, "复制", lambda p=pw: app.clipboard_guard.copy(p, "历史密码"), "secondary",
               width=HISTORY_ACTION_WIDTH, height=HISTORY_ACTION_HEIGHT, size=11).pack(side="right")
        button(row, "显示", lambda v=masked, p=pw: v.set(p if v.get().startswith("•") else _mask_password(p)),
               "ghost", width=HISTORY_ACTION_WIDTH, height=HISTORY_ACTION_HEIGHT, size=11).pack(side="right", padx=4)


# ═══════════════════════════ Recovery via backup schemes ═══════════════════════
class RecoveryDialog(Dialog):
    """Recover access & reset master password via file hash or 12-digit recovery code."""

    def __init__(self, app, on_recovered=None):
        super().__init__(app, "备用方案找回主密码", width=500)
        self.on_recovered = on_recovered
        self._file_hash: str | None = None
        status = app.vault.recovery_status()

        self._build_status_header(status)
        self._build_mode_switch(status)
        self._build_panels(status)
        self._build_new_password_fields()
        self.err = label(self.body, "", 12, "danger", wraplength=440, justify="left")
        self.err.pack(anchor="w", pady=(8, 0))
        self.footer("恢复并重置", self._submit)
        self._switch()
        self.present()

    def _build_status_header(self, status: dict) -> None:
        """Render the dialog title and the current recovery configuration status."""
        b = self.body
        label(b, "🔓  通过备用方案恢复密码库", 18, weight="bold").pack(anchor="w")
        label(
            b,
            f"已配置状态：文件密码 {'已配置' if status['has_file'] else '未配置'} · "
            f"可用恢复码 {status['codes_remaining']} 组",
            11, "text3",
        ).pack(anchor="w", pady=(4, 12))

    def _build_mode_switch(self, status: dict) -> None:
        """Render the segmented control choosing between file and code recovery."""
        b = self.body
        self.mode_var = ctk.StringVar(value="📁 文件密码恢复" if status["has_file"] else "🔢 12 位恢复码恢复")
        segmented(b, ["📁 文件密码恢复", "🔢 12 位恢复码恢复"], command=lambda _: self._switch(),
                  variable=self.mode_var).pack(anchor="w")

    def _build_panels(self, status: dict) -> None:
        """Build the file-password and recovery-code panels shown by the mode switch."""
        b = self.body
        self.panel = ctk.CTkFrame(b, fg_color="transparent")
        self.panel.pack(fill="x", pady=(12, 0))
        self._build_file_panel(status)
        self._build_code_panel()

    def _build_file_panel(self, status: dict) -> None:
        """Build the panel letting the user pick the backup key file."""
        self.file_pane = ctk.CTkFrame(self.panel, fg_color="transparent")
        button(self.file_pane, "📁  选择备用密钥文件…", self._pick_file, "secondary", height=38).pack(fill="x")
        self.file_lbl = label(
            self.file_pane,
            "请选择创建时指定的原始密钥文件" if status["has_file"] else "当前密码库尚未配置文件密码",
            11, "text2" if status["has_file"] else "warning", wraplength=440, justify="left",
        )
        self.file_lbl.pack(anchor="w", pady=(6, 0))

    def _build_code_panel(self) -> None:
        """Build the panel accepting a handwritten 12-digit recovery code."""
        self.code_pane = ctk.CTkFrame(self.panel, fg_color="transparent")
        label(self.code_pane, "请输入任一组未使用的 12 位手写恢复码（使用后自动失效）：", 12, "text2").pack(
            anchor="w", pady=(0, 6))
        self.code_e = entry(self.code_pane, "例如：1234 5678 9012", height=40, font=mono(14), justify="center")
        self.code_e.pack(fill="x")
        inner = self.code_e._entry
        inner._spg_no_ime = True
        inner.bind("<FocusIn>", lambda _e: win32.apply_widget_ime(inner, False), add="+")
        inner.bind("<FocusOut>", lambda _e: win32.apply_widget_ime(self, True), add="+")

    def _build_new_password_fields(self) -> None:
        """Build the new master password row, strength meter and confirmation row."""
        b = self.body
        field_label(b, "设置新的主密码 *")
        self.new_pw = PasswordField(b, "新主密码（至少 8 位）", on_change=lambda v: self.meter.set(v))
        self.new_pw.pack(fill="x")
        self.meter = StrengthMeter(b, compact=True)
        self.meter.pack(fill="x", pady=(6, 0))

        field_label(b, "确认新的主密码 *")
        self.new_pw2 = PasswordField(b, "再次输入新主密码")
        self.new_pw2.pack(fill="x")

    def _switch(self):
        for p in (self.file_pane, self.code_pane):
            p.pack_forget()
        if "文件" in self.mode_var.get():
            self.file_pane.pack(fill="x")
        else:
            self.code_pane.pack(fill="x")
            self.code_e.focus_set()

    def _pick_file(self):
        path = filedialog.askopenfilename(parent=self, title="选择备用密钥文件")
        if not path:
            return
        try:
            self._file_hash = recovery.hash_file_sha256(path)
        except ValueError as exc:
            self.file_lbl.configure(text=str(exc), text_color=C["danger"])
            return
        self.file_lbl.configure(text="✓ 已读取文件哈希摘要", text_color=C["success"])

    def _submit(self):
        use_file = "文件" in self.mode_var.get()
        credential, error = self._resolve_credential(use_file)
        if error is not None:
            self.err.configure(text=error)
            return

        new1, new2 = self.new_pw.get(), self.new_pw2.get()
        error = _master_password_error(new1, new2, "新主密码至少需要 8 位", "两次输入的新主密码不一致")
        if error is not None:
            self.err.configure(text=error)
            return
        if not _weak_master_confirmed(self.app, self, new1):
            return

        self.ok_btn.configure(state="disabled", text="正在恢复…")
        self.err.configure(text="")
        self.app.run_bg(lambda: self._recover(use_file, credential, new1), self._on_done, self._on_fail)

    def _resolve_credential(self, use_file: bool) -> tuple[str | None, str | None]:
        """Return the file hash or normalized recovery code plus an optional error."""
        if use_file:
            if not self._file_hash:
                return None, "请先选择备用密钥文件"
            return self._file_hash, None
        try:
            return recovery.normalize_code(self.code_e.get()), None
        except ValueError as exc:
            return None, str(exc)

    def _recover(self, use_file: bool, credential: str, new_password: str) -> str:
        """Run the recovery on a worker thread and return the success message."""
        if use_file:
            self.app.vault.recover_with_file(credential, new_password)
            return "已通过文件密码重置主密码并解锁"
        rem = self.app.vault.recover_with_code(credential, new_password)
        return f"已通过恢复码重置主密码并解锁（剩余可用恢复码 {rem} 组）"

    def _on_done(self, msg: str):
        self.close()
        if self.on_recovered:
            self.on_recovered(msg)

    def _on_fail(self, exc):
        self.ok_btn.configure(state="normal", text="恢复并重置")
        self.err.configure(text="验证未通过，请确认密钥文件或恢复码正确" if isinstance(exc, InvalidPassword) else str(exc))


# ═══════════════════════════ Anti-capture recovery codes dialog ═══════════════════════════
class RecoveryCodesDisplayDialog(Dialog):
    """Display newly generated 6x12-digit recovery codes with Windows capture protection."""

    def __init__(self, app, codes: list[str], on_saved=None):
        super().__init__(app, "重新生成手写恢复码", width=500)
        self.codes = list(codes)
        self.on_saved = on_saved
        self._build_warning()
        self._build_codes_grid()
        self._build_acknowledgement()
        self.footer("确认保存生效", self._save)
        self.ok_btn.configure(state="disabled")
        self.present()
        self._apply_capture_protect(True)
        self.after(CAPTURE_PROTECT_REAPPLY_MS,
                   lambda: self.winfo_exists() and self._apply_capture_protect(True))

    def _build_warning(self) -> None:
        """Render the anti-capture / pen-and-paper warning banner."""
        b = self.body
        label(b, "🔢  新的一组 6 位 × 12 数字恢复码", 17, weight="bold").pack(anchor="w")
        warn = ctk.CTkFrame(b, fg_color=C["danger_soft"], corner_radius=8)
        warn.pack(fill="x", pady=(10, 12))
        label(
            warn,
            "🔒 已开启防截屏与防录屏保护。请用纸笔手写记录于本子上，\n"
            "切勿写下软件名、账号或任何辅助辨认信息，确认保存后旧恢复码将全部作废。",
            11, "danger", wraplength=425, justify="left",
        ).pack(padx=12, pady=8)

    def _build_codes_grid(self) -> None:
        """Render the recovery codes in a two-column monospaced grid."""
        b = self.body
        grid = ctk.CTkFrame(b, fg_color=C["card2"], corner_radius=10)
        grid.pack(fill="x", pady=(0, 12))
        grid.grid_columnconfigure((0, 1), weight=1)
        for idx, code in enumerate(self.codes):
            ctk.CTkLabel(
                grid, text=f"{idx + 1}.  {recovery.format_code(code)}",
                font=mono(14, "bold"), text_color=C["text"], anchor="w",
            ).grid(row=idx // 2, column=idx % 2, sticky="w", padx=20, pady=8)

    def _build_acknowledgement(self) -> None:
        """Render the mandatory written-down acknowledgement checkbox."""
        b = self.body
        self.v_ack = ctk.BooleanVar(value=False)
        checkbox(
            b,
            "我已使用纸笔妥善抄写以上 6 组恢复码，且未记录任何辅助辨认信息",
            self.v_ack,
            lambda: self.ok_btn.configure(state="normal" if self.v_ack.get() else "disabled"),
        ).pack(anchor="w")

    def _apply_capture_protect(self, enabled: bool):
        try:
            win32.set_capture_protection(win32.toplevel_hwnd(self), enabled)
        except Exception:
            pass

    def close(self):
        self._apply_capture_protect(False)
        super().close()

    def _save(self):
        if not self.v_ack.get():
            return
        self.ok_btn.configure(state="disabled", text="正在写入…")

        def done(_):
            self.close()
            self.app.toast.show("已更新 6 组手写恢复码", "success")
            if self.on_saved:
                self.on_saved()

        self.app.run_bg(lambda: self.app.vault.set_recovery_codes(self.codes), done,
                        lambda exc: show_error(self.app, "保存失败", str(exc), parent=self))


# ═══════════════════════════ Debug mode 5-second security warning ═══════════════════════════
class DebugModeWarningDialog(Dialog):
    """Mandatory 5-second security warning gate before enabling Debug Mode."""

    WAIT_SECONDS = DEBUG_WAIT_SECONDS

    def __init__(self, app):
        super().__init__(app, "安全警告 · 开启调试模式", width=500)
        self._remaining = self.WAIT_SECONDS
        self._tick_job = None
        self._build_warning_block()
        self._build_actions()
        self.present()
        self._tick_job = self.after(TICK_INTERVAL_MS, self._tick)

    def _build_warning_block(self) -> None:
        """Render the risk explanation and the post-countdown hint."""
        b = self.body
        label(b, "⚠️  调试模式安全风险警告", 18, "danger", weight="bold").pack(anchor="w")

        warn = ctk.CTkFrame(b, fg_color=C["danger_soft"], corner_radius=10)
        warn.pack(fill="x", pady=(12, 12))
        label(
            warn,
            "开启调试模式后，软件将在本地日志文件中持续记录：\n"
            "• 全部界面操作、窗口拖拽、页面切换与锁屏状态事件\n"
            "• 密码、口令、PIN 与密钥的完整生成过程及生成结果\n"
            "• 未捕获异常与底层崩溃堆栈（用于排查闪退来源）\n\n"
            "⚠ 风险提示：调试日志以明文保存在本地磁盘，可能泄露敏感信息。\n"
            "请仅在排查问题时临时开启，排查完成后务必立即关闭并清空日志！",
            12,
            "danger",
            wraplength=430,
            justify="left",
        ).pack(anchor="w", padx=14, pady=12)

        label(
            b,
            "倒计时结束后点击确定，还需要再输入一次锁屏主密码验证身份。",
            11,
            "text2",
            wraplength=440,
            justify="left",
        ).pack(anchor="w")

    def _build_actions(self) -> None:
        """Render the countdown-gated confirm button and the cancel button."""
        _, self.ok_btn = _action_row(
            self.body,
            f"请阅读安全警告 ({self._remaining}s)",
            self._confirm,
            "取消",
            self.cancel,
            kind="danger",
            ok_width=DEBUG_OK_WIDTH,
        )

    def _tick(self):
        self._tick_job = None
        if not self.winfo_exists():
            return
        self._remaining -= 1
        if self._remaining > 0:
            self.ok_btn.configure(text=f"请阅读安全警告 ({self._remaining}s)", state="disabled")
            self._tick_job = self.after(TICK_INTERVAL_MS, self._tick)
        else:
            self.ok_btn.configure(text="我已了解风险，继续验证", state="normal")

    def _confirm(self):
        if self._remaining > 0:
            return
        self.result = True
        self.close()

    def close(self):
        if self._tick_job:
            try:
                self.after_cancel(self._tick_job)
            except Exception:
                pass
            self._tick_job = None
        super().close()

    @classmethod
    def ask(cls, app) -> bool:
        """Show the warning modally and return whether the user confirmed."""
        d = cls(app)
        app.wait_window(d)
        return bool(d.result)
