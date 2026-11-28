"""Lock screen (obfuscated input + persistent lockout) & 3-step first-run creation wizard."""

from __future__ import annotations

import math
from tkinter import filedialog

import customtkinter as ctk
from PIL import Image

from ..core import debug_log, recovery
from ..core.crypto import CorruptVault, InvalidPassword
from ..core.lockout import format_duration
from ..core.strength import evaluate
from ..platform import win32
from .animator import animate, cancel_subtree, lerp, lerp_color, resolve_color
from .backdrop import WallpaperCanvas
from .theme import C, f, mono
from .widgets import (
    ObfuscatedPasswordEntry,
    PasswordField,
    StrengthMeter,
    WindowTrafficLights,
    button,
    checkbox,
    divider,
    label,
)


# ── Card geometry ──
CARD_PAD_X = 36
CARD_PAD_Y = 28
CARD_CORNER_RADIUS = 16
TRAFFIC_PILL_X = 16
TRAFFIC_PILL_Y = 12
TRAFFIC_PILL_Y_HIDDEN = -44
TRAFFIC_PILL_RADIUS = 13
CARD_BORDER = ("#CBD5E1", "#334460")

# ── Vertical resting positions (rely fractions) ──
CARD_RELY_LOADING = 0.50
CARD_RELY_CREATE = 0.56
CARD_RELY_UNLOCK = 0.64
CARD_RELY_OFFSCREEN = 1.34

# ── Loading card ──
LOADING_W = 330
LOADING_H = 220
LOGO_PX_UNLOCK = 54
LOGO_PX_WIZARD = 38

# ── Animation timings (ms) ──
LOADING_FADE_MS = 180
LOADING_SLIDE_MS = 260
LOCK_IN_MS = 260
LOCK_OUT_MS = 220
TRAFFIC_IN_MS = 210
TRAFFIC_OUT_MS = 160
SHAKE_MS = 220
SHAKE_AMPLITUDE = 8
SHAKE_CYCLES = 4
LOCKOUT_TICK_MS = 1000

# ── Unlock form ──
UNLOCK_ENTRY_W = 330
UNLOCK_ENTRY_H = 40
UNLOCK_BTN_H = 42
UNLOCK_SUBMIT_TEXT = "解锁"
FORGOT_LINK_TEXT = "找回密码"
TOAST_LOCKED_MS = 3000
TOAST_WRONG_PW_LOCKED_MS = 3600
TOAST_ERROR_MS = 4000

# ── Wizard ──
WIZARD_W = 390
WIZARD_WRAP = 390
WARN_WRAP = 375
MIN_MASTER_PW_LEN = 8
MIN_STRENGTH_LEVEL = 2
CODES_PER_ROW = 2
CODE_CELL_PADX = 18
CODE_CELL_PADY = 8

# ── Easing presets ──
EASE_OUT = "cubic_out"
EASE_IN = "cubic_in"
EASE_IN_OUT = "cubic_in_out"
EASE_LINEAR = "linear"


class LockScreen(WallpaperCanvas):
    """Lock screen with obfuscated input, persistent lockout and the first-run creation wizard."""

    def __init__(self, app, start_hidden_below: bool = False, loading_mode: bool = False):
        super().__init__(app, app)
        self.pack_propagate(False)
        self.grid_propagate(False)
        self.creating = not app.vault.exists()
        self._lock_job = None
        self._capture_protected = False
        self._loading_mode = bool(loading_mode)
        self._loading_body = None
        self._loading_title = None
        self._loading_sub = None
        self._content_built = False

        self.app.bind_drag(self)

        self._build_traffic_pill(start_hidden_below)
        self._build_card(start_hidden_below)

        self.bind("<Destroy>", self._on_destroy, add="+")

        if self._loading_mode:
            self._build_loading()
        else:
            self._mount_lock_content()

    # ═══════════════════════════ Construction ═══════════════════════════
    def _build_traffic_pill(self, start_hidden_below: bool) -> None:
        """Build the floating window-control pill above the lock card."""
        tl_pill = ctk.CTkFrame(
            self,
            fg_color=C["card"],
            bg_color=self.app.glass_bg_color(),
            corner_radius=TRAFFIC_PILL_RADIUS,
            border_width=1,
            border_color=CARD_BORDER,
        )
        self.app.register_glass(tl_pill, page=self)
        tl_pill.place(
            x=TRAFFIC_PILL_X,
            y=TRAFFIC_PILL_Y_HIDDEN if start_hidden_below else TRAFFIC_PILL_Y,
            anchor="nw",
        )
        WindowTrafficLights(tl_pill, self.app, bg_color=C["card"]).pack(padx=10, pady=6)
        self.traffic_pill = tl_pill

    def _build_card(self, start_hidden_below: bool) -> None:
        """Build the glass card that hosts either the loading body or the lock content."""
        card = ctk.CTkFrame(
            self,
            fg_color=C["card"],
            bg_color=self.app.glass_bg_color(),
            corner_radius=CARD_CORNER_RADIUS,
            border_width=1,
            border_color=CARD_BORDER,
        )
        self.app.register_glass(card, page=self)
        self._target_rely = CARD_RELY_CREATE if self.creating else CARD_RELY_UNLOCK
        init_rely = (
            CARD_RELY_LOADING
            if self._loading_mode
            else (CARD_RELY_OFFSCREEN if start_hidden_below else self._target_rely)
        )
        card.place(relx=0.5, rely=init_rely, anchor="center")
        self.card = card
        self.body = ctk.CTkFrame(card, fg_color="transparent")

    def _build_loading(self) -> None:
        """Build centered Loading card matching the lock screen card footprint."""
        lb = ctk.CTkFrame(self.card, fg_color="transparent", width=LOADING_W, height=LOADING_H)
        lb.pack_propagate(False)
        lb.grid_propagate(False)
        lb.pack(padx=CARD_PAD_X, pady=CARD_PAD_Y)

        inner = ctk.CTkFrame(lb, fg_color="transparent")
        inner.place(relx=0.5, rely=0.5, anchor="center")

        self._loading_title = ctk.CTkLabel(
            inner,
            text="Loading",
            font=f(30, "bold"),
            text_color=C["text"],
            anchor="center",
            justify="center",
        )
        self._loading_title.pack(anchor="center")

        self._loading_sub = ctk.CTkLabel(
            inner,
            text="安全程序正在准备可能需要较长时间准备",
            font=f(12),
            text_color=C["text3"],
            anchor="center",
            justify="center",
        )
        self._loading_sub.pack(anchor="center", pady=(12, 0))
        self._loading_body = lb

    def _mount_lock_content(self) -> None:
        if self._content_built:
            return
        self._content_built = True
        self.body.pack(padx=CARD_PAD_X, pady=CARD_PAD_Y)
        if self.creating:
            self._build_wizard()
        else:
            self._build_unlock()

    # ═══════════════════════════ Loading → lock transition ═══════════════════════════
    def transition_from_loading(self, on_done=None) -> None:
        """Seamless transition: fade out Loading text -> glide card down -> show lock screen content."""
        if not self.winfo_exists() or not self._loading_mode:
            if on_done:
                on_done()
            return
        self._loading_mode = False
        self._fade_loading_text(lambda: self._slide_card_down(on_done))

    def _fade_loading_text(self, on_faded) -> None:
        """Dissolve the Loading title and subtitle into the card background color."""
        card_bg = resolve_color(C["card"])
        title_start = resolve_color(C["text"])
        sub_start = resolve_color(C["text3"])

        def step_fade(p: float) -> None:
            if not self.winfo_exists():
                return
            if self._loading_title is not None and self._loading_title.winfo_exists():
                self._loading_title.configure(text_color=lerp_color(title_start, card_bg, p))
            if self._loading_sub is not None and self._loading_sub.winfo_exists():
                self._loading_sub.configure(text_color=lerp_color(sub_start, card_bg, p))

        animate(self, "loading_fade", LOADING_FADE_MS, step_fade, easing=EASE_IN, on_done=on_faded)

    def _slide_card_down(self, on_done=None) -> None:
        """Glide the card from the centered loading spot down to its lock-screen resting place."""
        if not self.winfo_exists():
            return
        start_rely = CARD_RELY_LOADING
        end_rely = self._target_rely

        def step_move(p: float) -> None:
            if self.card.winfo_exists():
                self.card.place_configure(relx=0.5, rely=lerp(start_rely, end_rely, p), anchor="center")

        def finish_reveal() -> None:
            if not self.winfo_exists():
                return
            self._discard_loading_body()
            self.card.place_configure(relx=0.5, rely=end_rely, anchor="center")
            self._mount_lock_content()
            self.update_idletasks()
            if on_done:
                on_done()

        animate(self.card, "loading_slide", LOADING_SLIDE_MS, step_move, easing=EASE_IN_OUT, on_done=finish_reveal)

    def _discard_loading_body(self) -> None:
        """Destroy the loading body and drop every reference to its labels."""
        if self._loading_body is not None:
            try:
                if self._loading_body.winfo_exists():
                    self._loading_body.destroy()
            except Exception:
                pass
            self._loading_body = None
            self._loading_title = None
            self._loading_sub = None

    # ═══════════════════════════ Entrance / exit ═══════════════════════════
    def animate_in(self) -> None:
        """Slide lock card straight up from below the bottom edge."""
        if not self.winfo_exists():
            return
        start_rely = CARD_RELY_OFFSCREEN
        end_rely = self._target_rely
        self.card.place_configure(relx=0.5, x=0, rely=start_rely, anchor="center")
        animate(
            self.card,
            "lock_in",
            LOCK_IN_MS,
            lambda p: self.card.place_configure(rely=lerp(start_rely, end_rely, p)),
            easing=EASE_OUT,
        )
        if self.traffic_pill.winfo_exists():
            self.traffic_pill.place_configure(x=TRAFFIC_PILL_X, y=TRAFFIC_PILL_Y_HIDDEN, anchor="nw")
            animate(
                self.traffic_pill,
                "tl_in",
                TRAFFIC_IN_MS,
                lambda p: self.traffic_pill.place_configure(y=round(lerp(float(TRAFFIC_PILL_Y_HIDDEN), float(TRAFFIC_PILL_Y), p))),
                easing=EASE_OUT,
            )

    def animate_out(self, on_done) -> None:
        """Exit lock card straight downward off the bottom edge, leaving pure wallpaper."""
        if not self.winfo_exists():
            on_done()
            return
        start_rely = self._target_rely
        end_rely = CARD_RELY_OFFSCREEN
        if self.traffic_pill.winfo_exists():
            animate(
                self.traffic_pill,
                "tl_out",
                TRAFFIC_OUT_MS,
                lambda p: self.traffic_pill.place_configure(y=round(lerp(float(TRAFFIC_PILL_Y), float(TRAFFIC_PILL_Y_HIDDEN), p))),
                easing=EASE_IN,
            )
        animate(
            self.card,
            "lock_out",
            LOCK_OUT_MS,
            lambda p: self.card.place_configure(rely=lerp(start_rely, end_rely, p)),
            easing=EASE_IN,
            on_done=on_done,
        )

    def shake_card(self) -> None:
        """Shake the password entry and the card to signal a rejected attempt."""
        if hasattr(self, "pw") and self.pw.winfo_exists():
            self.pw.shake()
        if not self.card.winfo_exists():
            return
        animate(
            self.card,
            "lock_shake",
            SHAKE_MS,
            lambda p: self.card.place_configure(
                x=round(SHAKE_AMPLITUDE * math.sin(p * math.pi * SHAKE_CYCLES) * (1.0 - p))
            ),
            easing=EASE_LINEAR,
            on_done=lambda: self.card.winfo_exists() and self.card.place_configure(x=0),
        )

    # ═══════════════════════════ Teardown & screen-capture protection ═══════════════════════════
    def _on_destroy(self, ev=None):
        if ev is not None and ev.widget is not self:
            return
        cancel_subtree(self)
        if self._lock_job:
            try:
                self.after_cancel(self._lock_job)
            except Exception:
                pass
            self._lock_job = None
        if self._capture_protected:
            self._capture_protected = False
            try:
                win32.set_capture_protection(win32.toplevel_hwnd(self.app), False)
            except Exception:
                pass

    def _set_capture_protect(self, enabled: bool):
        self._capture_protected = enabled
        win32.set_capture_protection(win32.toplevel_hwnd(self.app), enabled)

    def _load_logo(self, size_px: int) -> ctk.CTkImage | None:
        """Load the app icon at `size_px`, or None when the icon file is unavailable."""
        try:
            img = Image.open(self.app.icon_file)
            return ctk.CTkImage(img, img, size=(size_px, size_px))
        except Exception:
            return None

    # ═══════════════════════════ Unlock Mode ═══════════════════════════
    def _build_unlock(self):
        b = self.body
        logo = self._load_logo(LOGO_PX_UNLOCK)
        if logo is not None:
            ctk.CTkLabel(b, text="", image=logo).pack()
        else:
            label(b, "🔐", 34).pack()
        label(b, "SecurePassGen", 21, weight="bold").pack(pady=(10, 0))
        sub = "检测到旧版密码库，解锁后将自动升级为新加密格式" if self.app.vault.has_legacy() else "输入主密码以解锁密码库"
        label(b, sub, 12, "text2").pack(pady=(4, 22))

        # Immersive notebook-ruled horizontal line input directly above the unlock button
        self.pw = ObfuscatedPasswordEntry(
            b, "请输入主密码", width=UNLOCK_ENTRY_W, height=UNLOCK_ENTRY_H, on_submit=self.submit, underline=True
        )
        self.pw.pack(fill="x", pady=(0, 18))

        self.btn = button(b, UNLOCK_SUBMIT_TEXT, self.submit, height=UNLOCK_BTN_H, size=13)
        self.btn.pack(fill="x")

        # No error label under the button; only show clickable "找回密码" when failure threshold is reached
        self.forgot_btn = ctk.CTkLabel(
            b,
            text=FORGOT_LINK_TEXT,
            font=("Microsoft YaHei UI", 12, "underline"),
            text_color=C["primary"],
            cursor="hand2",
        )
        self.forgot_btn.bind("<Button-1>", lambda _e: self._open_recovery())
        self.forgot_btn.bind("<Enter>", lambda _e: self.forgot_btn.configure(text_color=C["primary_h"]))
        self.forgot_btn.bind("<Leave>", lambda _e: self.forgot_btn.configure(text_color=C["primary"]))
        if self.app.lockout.can_show_forgot:
            self.forgot_btn.pack(pady=(12, 0))

        if self.app.lockout.is_locked():
            self._tick_lockout()

    def focus_input(self) -> None:
        """Move keyboard focus to the master-password field when it is usable."""
        if not self.winfo_exists():
            return
        if not self.creating:
            if not self.app.lockout.is_locked() and hasattr(self, "pw") and self.pw.winfo_exists():
                self.pw.focus()
        elif hasattr(self, "pw") and self.pw.winfo_exists():
            self.pw.focus()

    def _apply_unlock_state(self, disabled: bool, text: str, focus: bool = False) -> None:
        """Apply the shared unlock-form state (entry, submit button and recovery link) in one place."""
        self.pw.set_disabled(disabled)
        self.btn.configure(state="disabled" if disabled else "normal", text=text)
        self.forgot_btn.configure(
            text_color=C["text3"] if disabled else C["primary"],
            cursor="arrow" if disabled else "hand2",
        )
        if focus and not disabled:
            self.pw.focus()

    def _busy(self, text: str):
        if self.creating:
            return
        self._apply_unlock_state(True, text)

    def _idle(self):
        if self.creating:
            self.finish_btn.configure(state="normal" if self.v_ack.get() else "disabled", text="✓ 完成创建并进入")
        else:
            self._apply_unlock_state(self.app.lockout.is_locked(), UNLOCK_SUBMIT_TEXT)

    def submit(self) -> None:
        """Validate the entered master password and start the background unlock attempt."""
        if self.creating:
            return
        if self.app.lockout.is_locked():
            rem = self.app.lockout.remaining_seconds()
            self.app.toast.show(f"密码库已锁定 · 请等待 {format_duration(rem)}", "info", TOAST_LOCKED_MS)
            self._tick_lockout()
            return
        if str(self.btn.cget("state")) == "disabled":
            return
        pw = self.pw.get()
        if not pw:
            self.app.toast.show("请输入主密码", "error")
            self.shake_card()
            return
        self._busy("正在解锁…")
        debug_log.log("AUTH", "unlock_attempt", pw_len=len(pw))
        self.app.run_bg(lambda: self.app.vault.unlock(pw), self._on_unlock_ok, self._on_unlock_fail)

    def _on_unlock_ok(self, msg: str | None = None):
        debug_log.log("AUTH", "unlock_success", entries=len(self.app.vault.entries), has_msg=bool(msg))
        self.app.lockout.reset()
        self.app.on_unlocked(msg)

    def _on_unlock_fail(self, exc):
        debug_log.log("AUTH", "unlock_failed", error=type(exc).__name__)
        if not self.winfo_exists():
            return
        if isinstance(exc, InvalidPassword):
            self._handle_invalid_password()
        elif isinstance(exc, CorruptVault):
            self._idle()
            self.app.toast.show(f"密码库文件损坏：{exc}", "error", TOAST_ERROR_MS)
        else:
            self._idle()
            self.app.toast.show(f"出错了：{exc}", "error", TOAST_ERROR_MS)

    def _handle_invalid_password(self) -> None:
        """Record the failure, surface the recovery link, then apply lockout or retry state."""
        self.app.lockout.record_failure()
        self.pw.clear()
        if self.app.lockout.can_show_forgot and not self.forgot_btn.winfo_ismapped():
            self.forgot_btn.pack(pady=(12, 0))
        if self.app.lockout.is_locked():
            rem = self.app.lockout.remaining_seconds()
            self.app.toast.show(f"密码验证错误 · 已锁定，请等待 {format_duration(rem)}", "error", TOAST_WRONG_PW_LOCKED_MS)
            self.shake_card()
            self._tick_lockout()
            return
        self._idle()
        self.app.toast.show("密码验证错误", "error")
        self.shake_card()
        self.pw.focus()

    def _tick_lockout(self):
        if not self.winfo_exists():
            return
        rem = self.app.lockout.remaining_seconds()
        if rem > 0:
            self._apply_unlock_state(True, f"已锁定 · 请等待 {format_duration(rem)}")
            self._lock_job = self.after(LOCKOUT_TICK_MS, self._tick_lockout)
        else:
            self._lock_job = None
            self._apply_unlock_state(False, UNLOCK_SUBMIT_TEXT, focus=True)

    def _open_recovery(self):
        if self.app.lockout.is_locked() or str(self.btn.cget("state")) == "disabled":
            return
        from .dialogs import RecoveryDialog
        RecoveryDialog(self.app, on_recovered=lambda msg: self._on_unlock_ok(msg))

    # ═══════════════════════════ 3-Step Wizard ═══════════════════════════
    def _build_wizard(self):
        b = self.body
        self._file_hash: str | None = None
        self._codes: list[str] = []

        self._build_wizard_header(b)
        divider(b, pady=(6, 12))

        # ── Step 1: Master Password ──
        self.step1 = ctk.CTkFrame(b, fg_color="transparent")
        self._build_step1_password(self.step1)

        # ── Step 2: File Password ──
        self.step2 = ctk.CTkFrame(b, fg_color="transparent")
        self._build_step2_file(self.step2)

        # ── Step 3: 6 x 12-digit Recovery Codes ──
        self.step3 = ctk.CTkFrame(b, fg_color="transparent")
        self._build_step3_codes(self.step3)

        self._to_step1()

    def _build_wizard_header(self, b) -> None:
        """Render the wizard icon, title and live step indicator."""
        head = ctk.CTkFrame(b, fg_color="transparent")
        head.pack(fill="x", pady=(0, 8))
        logo = self._load_logo(LOGO_PX_WIZARD)
        if logo is not None:
            ctk.CTkLabel(head, text="", image=logo).pack(side="left")
        htxt = ctk.CTkFrame(head, fg_color="transparent")
        htxt.pack(side="left", padx=(10, 0))
        label(htxt, "创建加密密码库", 18, weight="bold").pack(anchor="w")
        self.step_lbl = label(htxt, "步骤 1 / 3 · 设置主密码", 11, "primary", weight="bold")
        self.step_lbl.pack(anchor="w")

    def _build_step1_password(self, parent) -> None:
        """Step 1: master password with confirmation and a live strength meter."""
        label(parent, "请设置高强度主密码（英文输入）。接下来还需配置两项备用恢复方案。", 12, "text2",
              wraplength=WIZARD_WRAP, justify="left").pack(anchor="w", pady=(0, 12))
        self.pw = PasswordField(parent, "主密码（至少 8 位）",
                                on_change=lambda v: self.meter.set(v), width=WIZARD_W)
        self.pw.pack(fill="x")
        self.meter = StrengthMeter(parent, compact=True)
        self.meter.pack(fill="x", pady=(8, 10))
        self.pw2 = PasswordField(parent, "再次输入主密码", width=WIZARD_W)
        self.pw2.pack(fill="x")
        self.err1 = label(parent, "", 12, "danger")
        self.err1.pack(anchor="w", pady=(8, 0))
        button(parent, "下一步：配置文件密码 →", self._to_step2, height=40, size=13).pack(
            fill="x", pady=(10, 0))
        self.pw.entry.bind("<Return>", lambda _e: self._to_step2())
        self.pw2.entry.bind("<Return>", lambda _e: self._to_step2())

    def _build_step2_file(self, parent) -> None:
        """Step 2: pick a local file whose SHA-256 digest becomes the backup key."""
        label(parent, "备用方案一：文件密码（SHA-256 哈希密钥）", 14, weight="bold").pack(anchor="w")
        label(
            parent,
            "请选择本地任意一个不易变动的个人文件（如照片、证书、私密文档等）。\n"
            "系统仅提取该文件的 SHA-256 哈希摘要作为备用解密密钥，绝不保存文件路径或原文件。",
            12, "text2", wraplength=WIZARD_WRAP, justify="left",
        ).pack(anchor="w", pady=(6, 14))
        button(parent, "📁  选择密钥文件…", self._pick_key_file, "secondary", height=40, width=WIZARD_W).pack(
            fill="x")
        self.file_lbl = label(parent, "尚未选择密钥文件", 12, "text3", wraplength=WIZARD_WRAP, justify="left")
        self.file_lbl.pack(anchor="w", pady=(10, 14))
        row2 = ctk.CTkFrame(parent, fg_color="transparent")
        row2.pack(fill="x")
        button(row2, "← 上一步", self._to_step1, "secondary", width=110, height=38).pack(side="left")
        self.s2_next = button(row2, "下一步：生成手写恢复码 →", self._to_step3, height=38, state="disabled")
        self.s2_next.pack(side="right", fill="x", expand=True, padx=(10, 0))

    def _build_step3_codes(self, parent) -> None:
        """Step 3: handwritten recovery codes shown under screen-capture protection."""
        label(parent, "备用方案二：6 组 12 位一次性手写恢复码", 14, weight="bold").pack(anchor="w")
        warn = ctk.CTkFrame(parent, fg_color=C["danger_soft"], corner_radius=8)
        warn.pack(fill="x", pady=(8, 10))
        label(
            warn,
            "🔒 本界面已开启防截屏与防录屏保护。请用纸笔手写记录在笔记本上，\n"
            "且切勿写下软件名称、账号或任何辅助辨认信息，以免他人通过该线下备份文本登录。",
            11, "danger", wraplength=WARN_WRAP, justify="left",
        ).pack(padx=12, pady=8)

        self.codes_grid = ctk.CTkFrame(parent, fg_color=C["card2"], corner_radius=10)
        self.codes_grid.pack(fill="x", pady=(0, 10))
        self.codes_grid.grid_columnconfigure((0, 1), weight=1)

        self.v_ack = ctk.BooleanVar(value=False)
        checkbox(
            parent,
            "我已使用纸笔妥善抄写以上 6 组恢复码，且未记录任何辅助辨认信息",
            self.v_ack,
            lambda: self.finish_btn.configure(state="normal" if self.v_ack.get() else "disabled"),
        ).pack(anchor="w", pady=(0, 8))

        self.err3 = label(parent, "", 12, "danger")
        self.err3.pack(anchor="w")

        row3 = ctk.CTkFrame(parent, fg_color="transparent")
        row3.pack(fill="x", pady=(6, 0))
        button(row3, "← 上一步", self._to_step2_from_3, "secondary", width=96, height=38).pack(side="left")
        button(row3, "🔄 换一组", self._regen_codes, "secondary", width=92, height=38).pack(side="left", padx=8)
        self.finish_btn = button(row3, "✓ 完成创建并进入", self._finish_create, height=38, state="disabled")
        self.finish_btn.pack(side="right", fill="x", expand=True)

    def _show_step(self, idx: int):
        """Show wizard step `idx`, toggling screen-capture protection per step."""
        for s in (self.step1, self.step2, self.step3):
            s.pack_forget()
        if idx == 1:
            self._set_capture_protect(False)
            self.step_lbl.configure(text="步骤 1 / 3 · 设置主密码")
            self.step1.pack(fill="x")
            self.pw.focus()
        elif idx == 2:
            self._set_capture_protect(False)
            self.step_lbl.configure(text="步骤 2 / 3 · 配置文件密码")
            self.step2.pack(fill="x")
        else:
            self.step_lbl.configure(text="步骤 3 / 3 · 手写记录 6 组恢复码")
            if not self._codes:
                self._populate_codes()
            self.step3.pack(fill="x")
            self._set_capture_protect(True)

    def _to_step1(self):
        self._show_step(1)

    def _to_step2(self):
        pw, pw2 = self.pw.get(), self.pw2.get()
        if len(pw) < MIN_MASTER_PW_LEN:
            self._reject_step2("主密码至少需要 8 位")
            return
        if pw != pw2:
            self._reject_step2("两次输入的密码不一致")
            return
        if evaluate(pw).level < MIN_STRENGTH_LEVEL:
            self._reject_step2("主密码强度过弱，请增加长度或混合字符类型")
            return
        self.err1.configure(text="")
        self._show_step(2)

    def _reject_step2(self, message: str) -> None:
        """Report a step-1 validation failure inline and as a toast."""
        self.err1.configure(text=message)
        self.app.toast.show(message, "error")

    def _to_step2_from_3(self):
        self._show_step(2)

    def _pick_key_file(self):
        path = filedialog.askopenfilename(parent=self.app, title="选择作为备用密钥的本地文件")
        if not path:
            return
        try:
            digest = recovery.hash_file_sha256(path)
        except ValueError as exc:
            self.file_lbl.configure(text=str(exc), text_color=C["danger"])
            self.app.toast.show(str(exc), "error")
            return
        self._file_hash = digest
        self.file_lbl.configure(text="✓ 已提取文件 SHA-256 哈希摘要（仅保存摘要，不记录文件）",
                                text_color=C["success"])
        self.s2_next.configure(state="normal")

    def _to_step3(self):
        if not self._file_hash:
            return
        self._show_step(3)

    def _populate_codes(self):
        self._codes = recovery.generate_recovery_codes()
        for w in self.codes_grid.winfo_children():
            w.destroy()
        for idx, code in enumerate(self._codes):
            lbl = ctk.CTkLabel(
                self.codes_grid,
                text=f"{idx + 1}.  {recovery.format_code(code)}",
                font=mono(14, "bold"),
                text_color=C["text"],
                anchor="w",
            )
            lbl.grid(row=idx // CODES_PER_ROW, column=idx % CODES_PER_ROW, sticky="w",
                     padx=CODE_CELL_PADX, pady=CODE_CELL_PADY)

    def _regen_codes(self):
        self._populate_codes()
        self.v_ack.set(False)
        self.finish_btn.configure(state="disabled")

    def _finish_create(self):
        if not self.v_ack.get() or not self._file_hash or len(self._codes) != recovery.CODE_COUNT:
            return
        pw = self.pw.get()
        fhash = self._file_hash
        codes = list(self._codes)
        self.finish_btn.configure(state="disabled", text="正在生成密钥与加密库…")
        self.err3.configure(text="")

        def done(_):
            self._set_capture_protect(False)
            self._codes.clear()
            self._file_hash = None
            self.app.lockout.reset()
            self.app.on_unlocked("密码库已创建，双备用恢复方案配置完成")

        def fail(exc):
            self._idle()
            self.err3.configure(text=f"创建失败：{exc}")
            self.app.toast.show(f"创建失败：{exc}", "error", TOAST_ERROR_MS)

        self.app.run_bg(lambda: self.app.vault.create(pw, file_hash=fhash, recovery_codes=codes), done, fail)
