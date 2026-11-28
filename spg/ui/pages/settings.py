"""Application settings page: appearance & wallpaper, hotkeys, tray, security policy, data management.

The page is assembled from five small section builders (appearance, hotkey & tray, security
policy, debug mode, data management) so every domain stays independently readable. Public class
names, the constructor signature and public method names are stable: ``shell`` resolves
``SettingsPage`` and drives its ``on_show`` hook through them.
"""

from __future__ import annotations

import os
import tkinter as tk
from collections.abc import Callable, Mapping
from tkinter import filedialog
from typing import TYPE_CHECKING

import customtkinter as ctk

from ... import APP_NAME
from ...core import debug_log, paths, recovery
from ...core.settings import Settings
from ...platform import win32
from ..dialogs import (
    AskPasswordDialog,
    ChangeMasterDialog,
    DebugModeWarningDialog,
    RecoveryCodesDisplayDialog,
    ask_yes_no,
    show_error,
)
from ..theme import C
from ..widgets import Card, button, divider, label, option_menu, segmented, switch
from . import Page

if TYPE_CHECKING:  # pragma: no cover - typing only, avoids the runtime app/pages import cycle
    from ..app import App

AUTO_LOCK_CHOICES = {
    "从不": 0,
    "1 分钟": 1,
    "3 分钟": 3,
    "5 分钟": 5,
    "10 分钟": 10,
    "15 分钟": 15,
    "30 分钟": 30,
    "60 分钟": 60,
}
CLIP_CLEAR_CHOICES = {
    "不自动清除": 0,
    "15 秒": 15,
    "30 秒": 30,
    "60 秒": 60,
    "120 秒": 120,
}
THEME_CHOICES = {"深色": "dark", "浅色": "light", "跟随系统": "system"}
MOD_KEYSYMS = {"Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R",
               "Super_L", "Super_R", "Meta_L", "Meta_R", "Win_L", "Win_R"}

# ── Named constants (magic numbers lifted out for readability) ──

# Fallback labels used when a stored value is missing from its option table.
DEFAULT_THEME = "深色"
DEFAULT_AUTO_LOCK = "10 分钟"
DEFAULT_CLIP_CLEAR = "30 秒"

# Wallpaper preview thumbnail size, in logical pixels.
BG_PREVIEW_SIZE = (192, 108)
# Debounce applied before a slider edit reaches the backdrop.
BG_APPLY_DEBOUNCE_MS = 60

# Wallpaper profile slider ranges.
DIM_MAX = 85
BLUR_MAX = 16
BLUR_SLIDER_WIDTH = 120
OPACITY_MIN = 40
OPACITY_MAX = 100

# Recommended default wallpaper profile (mirrors the core.settings defaults).
BG_DEFAULT_DIM = 12
BG_DEFAULT_BLUR = 3
BG_DEFAULT_OPACITY = 85

# Global hotkey.
DEFAULT_HOTKEY = "Alt+S"

# Shared control metrics.
OPTION_WIDTH = 150
TOAST_LONG_MS = 4000


def _choice_label(choices: Mapping[str, int | str], value: int | str, default: str) -> str:
    """Return the label mapped to `value` in `choices`, or `default` when absent."""
    return next((k for k, v in choices.items() if v == value), default)


class SettingsPage(Page):
    """Settings page: appearance & wallpaper, global hotkey & tray, security policy, data."""

    def __init__(self, master, app: App):
        super().__init__(master, app)
        s = app.settings
        self._recording = False
        self._rec_bind_id = None
        self._bg_job = None

        self.setup_header("设置", "外观壁纸、全局快捷键、系统托盘与安全策略")
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        panel = Card(self, pad=14)
        panel.grid(row=1, column=0, sticky="nsew", padx=24, pady=(0, 22))
        scroll = ctk.CTkScrollableFrame(panel.body, fg_color="transparent")
        scroll.pack(fill="both", expand=True)

        self._build_appearance_section(scroll, s)
        divider(scroll, pady=(16, 14))
        self._build_hotkey_section(scroll, s)
        divider(scroll, pady=(14, 14))
        self._build_security_section(scroll, s)
        divider(scroll, pady=(14, 14))
        self._build_debug_section(scroll)
        divider(scroll, pady=(14, 14))
        self._build_data_section(scroll)

        self.bind("<Destroy>", self._on_settings_destroy, add="+")

    # ═══════════════════════════ Section builders ═══════════════════════════
    def _section_header(self, master: tk.Misc, text: str, pady: tuple[int, int] = (0, 10)) -> None:
        """Pack a bold section heading above a settings section."""
        label(master, text, 14, weight="bold").pack(anchor="w", pady=pady)

    def _build_appearance_section(self, master: tk.Misc, s: Settings) -> None:
        """Build the appearance section: theme switch, wallpaper preview and profile sliders."""
        self._section_header(master, "🎨  外观与背景壁纸", pady=(2, 10))

        th_row = ctk.CTkFrame(master, fg_color="transparent")
        th_row.pack(fill="x", pady=(0, 10))
        label(th_row, "界面主题", 12, "text2", width=110, anchor="w").pack(side="left")
        self.v_theme = ctk.StringVar(value=_choice_label(THEME_CHOICES, s.theme, DEFAULT_THEME))
        segmented(th_row, list(THEME_CHOICES), command=self._on_theme, variable=self.v_theme).pack(side="left")

        self.v_bg_enabled = ctk.BooleanVar(value=s.bg_enabled)
        self._add_switch(master, "启用背景图片（关闭后仅显示纯色极简背景）", self.v_bg_enabled,
                         self._on_bg_toggle, pady=(4, 10))

        bg_row = ctk.CTkFrame(master, fg_color="transparent")
        bg_row.pack(fill="x", pady=(0, 6))
        self.bg_preview_lbl = ctk.CTkLabel(bg_row, text="", width=BG_PREVIEW_SIZE[0],
                                           height=BG_PREVIEW_SIZE[1], corner_radius=8)
        self.bg_preview_lbl.pack(side="left")

        bg_ctrl = ctk.CTkFrame(bg_row, fg_color="transparent")
        bg_ctrl.pack(side="left", fill="both", expand=True, padx=(16, 0))
        b_acts = ctk.CTkFrame(bg_ctrl, fg_color="transparent")
        b_acts.pack(fill="x")
        button(b_acts, "🖼 选择自定义背景…", self._choose_bg, "secondary", width=148, height=32).pack(side="left")
        button(
            b_acts,
            f"↩ 恢复推荐默认 ({BG_DEFAULT_DIM}% / 模糊{BG_DEFAULT_BLUR} / {BG_DEFAULT_OPACITY}%)",
            self._reset_bg,
            "ghost",
            width=220,
            height=32,
        ).pack(side="left", padx=(8, 0))
        self.bg_path_lbl = label(bg_ctrl, self._bg_desc(), 11, "text3", anchor="w", wraplength=420, justify="left")
        self.bg_path_lbl.pack(anchor="w", pady=(6, 8))

        self._build_wallpaper_sliders(bg_ctrl, s)

        self._update_preview()
        self.app.on_theme_change(self._update_preview)

    def _build_wallpaper_sliders(self, master: tk.Misc, s: Settings) -> None:
        """Build the mask / blur / card-opacity slider grid."""
        sl_grid = ctk.CTkFrame(master, fg_color="transparent")
        sl_grid.pack(fill="x")
        sl_grid.grid_columnconfigure((1, 4), weight=1)

        label(sl_grid, "遮罩浓度", 11, "text2").grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.dim_val = label(sl_grid, f"{s.bg_dim}%", 11, "primary", weight="bold", width=40)
        self.dim_val.grid(row=0, column=2, padx=(6, 16))
        self.dim_slider = self._make_slider(sl_grid, 0, DIM_MAX, self._on_dim_change)
        self.dim_slider.set(s.bg_dim)
        self.dim_slider.grid(row=0, column=1, sticky="ew")

        label(sl_grid, "模糊度", 11, "text2").grid(row=0, column=3, sticky="w", padx=(0, 8))
        self.blur_slider = self._make_slider(sl_grid, 0, BLUR_MAX, self._on_blur_change,
                                             width=BLUR_SLIDER_WIDTH)
        self.blur_slider.set(s.bg_blur)
        self.blur_slider.grid(row=0, column=4, sticky="ew")
        self.blur_val = label(sl_grid, str(s.bg_blur), 11, "primary", weight="bold", width=26)
        self.blur_val.grid(row=0, column=5, padx=(6, 0))

        label(sl_grid, "卡片不透明度", 11, "text2").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=(8, 0))
        self.op_slider = self._make_slider(sl_grid, OPACITY_MIN, OPACITY_MAX, self._on_opacity_change)
        self.op_slider.set(s.card_opacity)
        self.op_slider.grid(row=1, column=1, columnspan=4, sticky="ew", pady=(8, 0))
        self.op_val = label(sl_grid, f"{s.card_opacity}%", 11, "primary", weight="bold", width=40)
        self.op_val.grid(row=1, column=5, padx=(6, 0), pady=(8, 0))

    def _build_hotkey_section(self, master: tk.Misc, s: Settings) -> None:
        """Build the global-hotkey recorder and the system-tray switches."""
        self._section_header(master, "⌨️  全局快捷键与系统托盘")
        self.v_hk_enabled = ctk.BooleanVar(value=s.hotkey_enabled)
        self._add_switch(master, "启用全局唤出 / 隐藏快捷键", self.v_hk_enabled, self._toggle_hotkey)

        hk_row = ctk.CTkFrame(master, fg_color="transparent")
        hk_row.pack(fill="x", pady=(10, 8))
        label(hk_row, "当前快捷键", 12, "text2").pack(side="left", padx=(0, 12))
        self.hk_badge = ctk.CTkLabel(hk_row, text=s.hotkey, font=("Consolas", 13, "bold"),
                                     fg_color=C["card2"], text_color=C["text"], corner_radius=8, padx=14, pady=6)
        self.hk_badge.pack(side="left")
        self.rec_btn = button(hk_row, "🎙 录制快捷键", self._toggle_record, "secondary", width=126, height=32)
        self.rec_btn.pack(side="left", padx=(10, 6))
        button(hk_row, f"恢复默认 {DEFAULT_HOTKEY}", self._reset_hotkey, "ghost", width=116, height=32,
               size=11).pack(side="left")
        self.hk_status = label(hk_row, "", 11, "text3")
        self.hk_status.pack(side="right")
        self._refresh_hotkey_status()

        self.v_close_tray = ctk.BooleanVar(value=s.close_to_tray)
        self._add_switch(master, "点击窗口关闭按钮 (✕) 时最小化到系统托盘", self.v_close_tray,
                         self._save_tray_opts, pady=(6, 4))
        self.v_start_min = ctk.BooleanVar(value=s.start_minimized)
        self._add_switch(master, "启动时直接最小化到系统托盘", self.v_start_min, self._save_tray_opts, pady=4)
        self.v_autostart = ctk.BooleanVar(value=win32.is_autostart_enabled(APP_NAME))
        self._add_switch(master, "开机自动启动并静默驻留托盘", self.v_autostart, self._toggle_autostart, pady=4)

    def _build_security_section(self, master: tk.Misc, s: Settings) -> None:
        """Build the security & privacy section: lock timeouts and recovery management."""
        self._section_header(master, "🔒  安全与隐私")
        g = ctk.CTkFrame(master, fg_color="transparent")
        g.pack(fill="x")
        self.v_lock = self._add_option_row(g, 0, "闲置自动锁定时间", AUTO_LOCK_CHOICES, s.auto_lock_minutes,
                                           DEFAULT_AUTO_LOCK, self._on_lock_timeout, pady=4)
        self.v_clip = self._add_option_row(g, 1, "剪贴板敏感内容自动清空", CLIP_CLEAR_CHOICES,
                                           s.clipboard_clear_seconds, DEFAULT_CLIP_CLEAR,
                                           self._on_clip_timeout, pady=8)

        self.v_lock_hide = ctk.BooleanVar(value=s.lock_on_hide)
        self._add_switch(master, "隐藏到系统托盘时立即锁定密码库", self.v_lock_hide, self._save_lock_hide,
                         pady=(6, 10))

        sec_btns = ctk.CTkFrame(master, fg_color="transparent")
        sec_btns.pack(fill="x")
        button(sec_btns, "🔑 修改主密码", lambda: ChangeMasterDialog(self.app), "secondary", width=128).pack(
            side="left")
        button(sec_btns, "📁 更换文件密码", self._setup_file_recovery, "secondary", width=136).pack(
            side="left", padx=(8, 0))
        button(sec_btns, "🔢 重新生成 6 组恢复码", self._regen_recovery_codes, "secondary", width=164).pack(
            side="left", padx=(8, 0))
        self.rec_status_lbl = label(master, "", 11, "text3", anchor="w")
        self.rec_status_lbl.pack(anchor="w", pady=(8, 0))
        self._refresh_recovery_status()

    def _build_debug_section(self, master: tk.Misc) -> None:
        """Build the debug-mode & crash-diagnostics section."""
        self._section_header(master, "🛠  调试模式与崩溃诊断", pady=(0, 6))
        label(
            master,
            "开启后将在本地 debug.log 中记录全部界面操作、密码/密钥生成过程及崩溃堆栈。"
            "开启前需阅读 5 秒安全警告并验证一次锁屏主密码。",
            11,
            "text3",
            wraplength=700,
            justify="left",
        ).pack(anchor="w", pady=(0, 8))
        self.v_debug = ctk.BooleanVar(value=self.app.settings.debug_mode)
        self._add_switch(master, "启用调试模式（记录所有操作、生成过程与崩溃来源）", self.v_debug,
                         self._on_debug_toggle, pady=(0, 6))
        self.debug_status_lbl = label(master, "", 11, "text3", anchor="w", wraplength=700, justify="left")
        self.debug_status_lbl.pack(anchor="w", pady=(0, 8))
        dbg_row = ctk.CTkFrame(master, fg_color="transparent")
        dbg_row.pack(fill="x", pady=(0, 2))
        button(dbg_row, "📄 打开调试日志", self._open_debug_log, "secondary", width=136).pack(side="left")
        button(dbg_row, "🧹 清空调试日志", self._clear_debug_log, "ghost", width=126).pack(side="left", padx=(8, 0))
        self._refresh_debug_status()

    def _build_data_section(self, master: tk.Misc) -> None:
        """Build the data-storage & danger-zone section."""
        self._section_header(master, "💾  数据存储与危险操作", pady=(0, 8))
        label(master, f"数据目录：{paths.data_dir()}", 12, "text2", wraplength=700, justify="left").pack(
            anchor="w", pady=(0, 10))
        drow = ctk.CTkFrame(master, fg_color="transparent")
        drow.pack(fill="x", pady=(0, 6))
        button(drow, "📁 打开数据目录", lambda: win32.open_path(paths.data_dir()), "secondary", width=136).pack(
            side="left")
        button(drow, "💾 导出加密备份 (.spv)", self._export_backup, "secondary", width=164).pack(
            side="left", padx=(10, 0))
        button(drow, "🗑 清空所有密码记录", self._clear_vault, "danger", width=160).pack(side="right")

    # ═══════════════════════════ Shared widget builders ═══════════════════════════
    def _add_switch(self, master: tk.Misc, text: str, variable: ctk.BooleanVar,
                    command: Callable[[], None], pady: tuple[int, int] | int | None = None) -> None:
        """Pack a labelled switch bound to `variable` with the shared vertical padding."""
        switch(master, text, variable, command).pack(anchor="w", pady=pady)

    def _add_option_row(self, master: tk.Misc, row: int, text: str, choices: Mapping[str, int | str],
                        value: int | str, default: str, command: Callable[[str], None],
                        pady: tuple[int, int] | int) -> ctk.StringVar:
        """Build one labelled option-menu row and return its bound StringVar."""
        label(master, text, 12, "text2").grid(row=row, column=0, sticky="w", pady=pady, padx=(0, 16))
        var = ctk.StringVar(value=_choice_label(choices, value, default))
        option_menu(master, list(choices), command=command, variable=var, width=OPTION_WIDTH).grid(
            row=row, column=1, sticky="w", pady=pady)
        return var

    def _make_slider(self, master: tk.Misc, from_: int, to: int,
                     command: Callable[[float], None], width: int = 0) -> ctk.CTkSlider:
        """Create a themed slider spanning [from_, to] wired to `command`."""
        kw: dict = {"width": width} if width else {}
        return ctk.CTkSlider(
            master,
            from_=from_,
            to=to,
            number_of_steps=to - from_,
            command=command,
            button_color=C["primary"],
            progress_color=C["primary"],
            fg_color=C["card2"],
            **kw,
        )

    def _slider_value(self, readout: ctk.CTkLabel, raw: float, unit: str) -> int:
        """Coerce a slider value, refresh its readout and schedule a debounced backdrop refresh."""
        val = int(float(raw))
        readout.configure(text=f"{val}{unit}")
        self._schedule_bg_apply()
        return val

    def _set_slider(self, slider: ctk.CTkSlider, readout: ctk.CTkLabel, value: int, unit: str) -> None:
        """Set a slider and its readout to `value` without emitting a change event."""
        slider.set(value)
        readout.configure(text=f"{value}{unit}")

    # ═══════════════════════════ Teardown ═══════════════════════════
    def _on_settings_destroy(self, ev: tk.Event | None = None) -> None:
        """Cancel the pending backdrop job and stop hotkey recording when the page is destroyed."""
        if ev is not None and ev.widget is not self:
            return
        if self._bg_job:
            try:
                self.after_cancel(self._bg_job)
            except Exception:
                pass
            self._bg_job = None
        if self._recording:
            self._stop_record()

    # ═══════════════════════════ Wallpaper handlers ═══════════════════════════
    def _bg_desc(self) -> str:
        """Describe the wallpaper currently in use (custom file name or the bundled default)."""
        p = (self.app.settings.bg_path or "").strip()
        if p and os.path.isfile(p):
            return f"当前自定义：{os.path.basename(p)}"
        return "当前：内置默认壁纸（已随软件打包）"

    def _update_preview(self) -> None:
        """Refresh the wallpaper preview thumbnail from the live backdrop."""
        if not self.winfo_exists():
            return
        im = self.app.backdrop.preview_image(BG_PREVIEW_SIZE)
        self._preview_img = ctk.CTkImage(im, im, size=BG_PREVIEW_SIZE)
        self.bg_preview_lbl.configure(image=self._preview_img)

    def _schedule_bg_apply(self) -> None:
        """Debounce backdrop updates while a wallpaper slider is being dragged."""
        if self._bg_job:
            self.after_cancel(self._bg_job)
        self._bg_job = self.after(BG_APPLY_DEBOUNCE_MS, self._apply_bg_now)

    def _apply_bg_now(self, clear_source: bool = False) -> None:
        """Persist the wallpaper settings and re-render the backdrop immediately."""
        self._bg_job = None
        if not self.winfo_exists():
            return
        self.app.settings.save()
        self.app.refresh_backdrop(clear_source=clear_source)
        self._update_preview()

    def _on_bg_toggle(self) -> None:
        """Enable or disable the background image."""
        self.app.settings.bg_enabled = self.v_bg_enabled.get()
        self._apply_bg_now(clear_source=False)

    def _on_dim_change(self, v: float) -> None:
        """Apply the mask-concentration slider."""
        self.app.settings.bg_dim = self._slider_value(self.dim_val, v, "%")

    def _on_blur_change(self, v: float) -> None:
        """Apply the blur slider."""
        self.app.settings.bg_blur = self._slider_value(self.blur_val, v, "")

    def _on_opacity_change(self, v: float) -> None:
        """Apply the card-opacity slider."""
        self.app.settings.card_opacity = self._slider_value(self.op_val, v, "%")

    def _choose_bg(self) -> None:
        """Pick a custom wallpaper image and apply it right away."""
        path = filedialog.askopenfilename(
            parent=self.app,
            title="选择背景图片",
            filetypes=[("图片文件", "*.jpg *.jpeg *.png *.webp *.bmp"), ("所有文件", "*.*")],
        )
        if not path:
            return
        self.app.settings.bg_path = path
        self.app.settings.bg_enabled = True
        self.v_bg_enabled.set(True)
        self.bg_path_lbl.configure(text=self._bg_desc())
        self._apply_bg_now(clear_source=True)
        self.app.toast.show("已更新背景图片", "success")

    def _reset_bg(self) -> None:
        """Restore the recommended default wallpaper profile."""
        self.app.settings.bg_path = ""
        self.app.settings.bg_enabled = True
        self.app.settings.bg_dim = BG_DEFAULT_DIM
        self.app.settings.bg_blur = BG_DEFAULT_BLUR
        self.app.settings.card_opacity = BG_DEFAULT_OPACITY
        self.v_bg_enabled.set(True)
        self._set_slider(self.dim_slider, self.dim_val, BG_DEFAULT_DIM, "%")
        self._set_slider(self.blur_slider, self.blur_val, BG_DEFAULT_BLUR, "")
        self._set_slider(self.op_slider, self.op_val, BG_DEFAULT_OPACITY, "%")
        self.bg_path_lbl.configure(text=self._bg_desc())
        self._apply_bg_now(clear_source=True)
        self.app.toast.show("已恢复推荐默认背景设置", "info")

    # ═══════════════════════════ Debug mode handlers ═══════════════════════════
    def _refresh_debug_status(self) -> None:
        """Show whether debug mode is on, together with the log file location."""
        log_path = paths.debug_log_file()
        if self.app.settings.debug_mode:
            self.debug_status_lbl.configure(
                text=f"● 调试模式已开启（正在记录全部操作、生成过程与崩溃堆栈） · 日志：{log_path}",
                text_color=C["warning"],
            )
        else:
            self.debug_status_lbl.configure(
                text=f"● 调试模式已关闭（默认安全状态） · 日志位置：{log_path}",
                text_color=C["text3"],
            )

    def _on_debug_toggle(self) -> None:
        """Toggle debug mode: disabling is immediate, enabling runs the security gate."""
        if not self.v_debug.get():
            self._disable_debug_mode()
            return
        self._request_debug_enable()

    def _disable_debug_mode(self) -> None:
        """Turn debug mode off and persist the change."""
        self.app.settings.debug_mode = False
        self.app.settings.save()
        self.app.apply_debug_mode()
        self._refresh_debug_status()
        self.app.toast.show("已关闭调试模式", "info")

    def _request_debug_enable(self) -> None:
        """Run the 5-second warning plus master-password verification that unlocks debug mode."""
        # Keep visual toggle OFF until 5-second warning + master password verification succeed
        self.v_debug.set(False)
        if not DebugModeWarningDialog.ask(self.app):
            return
        pw = AskPasswordDialog.ask(
            self.app,
            "验证锁屏主密码",
            "开启调试模式前，请输入一次锁屏主密码以确认身份：",
            ok_text="验证并开启",
            kind="danger",
        )
        if not pw:
            return
        self.app.run_bg(lambda: self.app.vault.verify_master(pw), self._on_debug_verified)

    def _on_debug_verified(self, ok: bool) -> None:
        """Apply the master-password verification result for enabling debug mode."""
        if not self.winfo_exists():
            return
        if not ok:
            show_error(self.app, "验证失败", "锁屏主密码错误，未能开启调试模式。")
            self.v_debug.set(False)
            return
        self.app.settings.debug_mode = True
        self.app.settings.save()
        self.app.apply_debug_mode()
        self.v_debug.set(True)
        self._refresh_debug_status()
        self.app.toast.show("调试模式已开启，操作与生成日志将写入本地 debug.log", "warning", TOAST_LONG_MS)

    def _open_debug_log(self) -> None:
        """Open the debug log in the OS file manager, or report that none exists yet."""
        log_path = paths.debug_log_file()
        if not os.path.exists(log_path):
            self.app.toast.show("当前尚无调试日志文件", "info")
            return
        win32.open_path(log_path)

    def _clear_debug_log(self) -> None:
        """Truncate the debug log file."""
        debug_log.clear_log(paths.debug_log_file())
        self.app.toast.show("已清空调试日志", "info")

    # ═══════════════════════════ Recovery handlers ═══════════════════════════
    def on_show(self) -> None:
        """Refresh the recovery status whenever the page is shown."""
        self._refresh_recovery_status()

    def _refresh_recovery_status(self) -> None:
        """Show the recovery-file state and the remaining handwritten recovery codes."""
        if not self.app.vault.is_unlocked:
            return
        st = self.app.vault.recovery_status()
        f_txt = "已配置" if st["has_file"] else "未配置"
        self.rec_status_lbl.configure(
            text=f"备用恢复状态：文件密码 {f_txt} · 剩余可用 12 位手写恢复码 {st['codes_remaining']} 组"
        )

    def _setup_file_recovery(self) -> None:
        """Replace the recovery key file after verifying the current master password."""
        pw = AskPasswordDialog.ask(self.app, "验证主密码", "更换备用文件密码前，请输入当前主密码确认：")
        if not pw:
            return
        self.app.run_bg(lambda: self.app.vault.verify_master(pw), self._on_recovery_pw_verified)

    def _on_recovery_pw_verified(self, ok: bool) -> None:
        """Pick the new recovery key file and store its hash once the password is verified."""
        if not ok:
            show_error(self.app, "验证失败", "主密码错误")
            return
        path = filedialog.askopenfilename(parent=self.app, title="选择新的备用密钥文件")
        if not path:
            return
        try:
            fhash = recovery.hash_file_sha256(path)
        except ValueError as exc:
            show_error(self.app, "读取失败", str(exc))
            return
        self.app.run_bg(
            lambda: self.app.vault.set_file_recovery(fhash),
            lambda _: (self._refresh_recovery_status(), self.app.toast.show("备用文件密码已更新", "success")),
            lambda exc: show_error(self.app, "保存失败", str(exc)),
        )

    def _regen_recovery_codes(self) -> None:
        """Regenerate the handwritten recovery codes after verifying the master password."""
        pw = AskPasswordDialog.ask(self.app, "验证主密码", "重新生成 6 组手写恢复码将使旧恢复码失效，请输入当前主密码确认：")
        if not pw:
            return
        self.app.run_bg(lambda: self.app.vault.verify_master(pw), self._on_regen_pw_verified)

    def _on_regen_pw_verified(self, ok: bool) -> None:
        """Display the freshly generated recovery codes once the password is verified."""
        if not ok:
            show_error(self.app, "验证失败", "主密码错误")
            return
        codes = recovery.generate_recovery_codes()
        RecoveryCodesDisplayDialog(self.app, codes, on_saved=self._refresh_recovery_status)

    # ═══════════════════════════ Hotkey handlers ═══════════════════════════
    def _refresh_hotkey_status(self, last_msg: str | None = None, ok: bool = True) -> None:
        """Repaint the hotkey badge and its registration status."""
        self.hk_badge.configure(text=self.app.settings.hotkey)
        if not self.app.settings.hotkey_enabled:
            self.hk_status.configure(text="● 已禁用", text_color=C["text3"])
        elif self.app.hotkey.active_spec:
            self.hk_status.configure(text=f"● 已生效 ({self.app.hotkey.active_spec})", text_color=C["success"])
        elif last_msg and not ok:
            self.hk_status.configure(text=f"● {last_msg}", text_color=C["danger"])
        else:
            self.hk_status.configure(text="● 未注册", text_color=C["warning"])

    def _commit_hotkey(self) -> tuple[bool, str]:
        """Persist the hotkey settings, re-register the global hotkey and refresh the status."""
        self.app.settings.save()
        ok, msg = self.app.apply_hotkey()
        self._refresh_hotkey_status(msg, ok)
        return ok, msg

    def _toggle_hotkey(self) -> None:
        """Enable or disable the global show/hide hotkey."""
        self.app.settings.hotkey_enabled = self.v_hk_enabled.get()
        ok, msg = self._commit_hotkey()
        if self.app.settings.hotkey_enabled:
            self.app.toast.show(f"全局快捷键已启用：{msg}" if ok else msg, "success" if ok else "warning")
        else:
            self.app.toast.show("全局快捷键已禁用", "info")

    def _reset_hotkey(self) -> None:
        """Restore the default global hotkey."""
        self._stop_record()
        self.app.settings.hotkey = DEFAULT_HOTKEY
        self.app.settings.hotkey_enabled = True
        self.v_hk_enabled.set(True)
        ok, msg = self._commit_hotkey()
        self.app.toast.show(f"已恢复默认快捷键 {DEFAULT_HOTKEY}" if ok else msg, "success" if ok else "warning")

    def _toggle_record(self) -> None:
        """Start or stop recording a new hotkey combination."""
        if self._recording:
            self._stop_record()
        else:
            self._recording = True
            self.rec_btn.configure(text="请按下组合键 (Esc取消)…")
            self._rec_bind_id = self.app.bind("<KeyPress>", self._on_record_key)

    def _stop_record(self) -> None:
        """Unbind the recording handler and restore the record button label."""
        if self._rec_bind_id:
            try:
                self.app.unbind("<KeyPress>", self._rec_bind_id)
            except Exception:
                pass
            self._rec_bind_id = None
        self._recording = False
        self.rec_btn.configure(text="🎙 录制快捷键")

    def _on_record_key(self, ev: tk.Event) -> str:
        """Capture a modifier+key combination and install it as the global hotkey."""
        if ev.keysym == "Escape":
            self._stop_record()
            return "break"
        if ev.keysym in MOD_KEYSYMS:
            return "break"
        mods = win32.current_modifiers()
        key_name = win32.VK_TO_NAME.get(ev.keycode)
        if not mods or not key_name:
            self.app.toast.show("请按 修饰键 + 字母/数字/功能键（例如 Alt+S）", "warning")
            return "break"
        spec = "+".join(mods + [key_name])
        self._stop_record()
        self.app.settings.hotkey = spec
        self.app.settings.hotkey_enabled = True
        self.v_hk_enabled.set(True)
        ok, msg = self._commit_hotkey()
        self.app.toast.show(f"全局快捷键已更新为 {msg}" if ok else msg, "success" if ok else "error")
        return "break"

    # ═══════════════════════════ Tray & policy handlers ═══════════════════════════
    def _save_tray_opts(self) -> None:
        """Persist the close-to-tray and start-minimized switches."""
        self.app.settings.close_to_tray = self.v_close_tray.get()
        self.app.settings.start_minimized = self.v_start_min.get()
        self.app.settings.save()

    def _toggle_autostart(self) -> None:
        """Enable or disable the Windows logon autostart entry."""
        enabled = self.v_autostart.get()
        try:
            win32.set_autostart(APP_NAME, enabled)
            self.app.toast.show("已开启开机自启动" if enabled else "已关闭开机自启动", "success")
        except OSError as exc:
            self.v_autostart.set(not enabled)
            self.app.toast.show(f"设置开机自启失败：{exc}", "error")

    def _on_lock_timeout(self, choice: str) -> None:
        """Apply the idle auto-lock timeout selection."""
        self.app.settings.auto_lock_minutes = AUTO_LOCK_CHOICES[choice]
        self.app.settings.save()

    def _on_clip_timeout(self, choice: str) -> None:
        """Apply the clipboard auto-clear timeout selection."""
        self.app.settings.clipboard_clear_seconds = CLIP_CLEAR_CHOICES[choice]
        self.app.settings.save()

    def _save_lock_hide(self) -> None:
        """Persist the lock-on-hide switch."""
        self.app.settings.lock_on_hide = self.v_lock_hide.get()
        self.app.settings.save()

    def _on_theme(self, choice: str) -> None:
        """Apply the theme selection."""
        self.app.set_theme(THEME_CHOICES[choice])

    # ═══════════════════════════ Backup & danger zone ═══════════════════════════
    def _export_backup(self) -> None:
        """Export an encrypted .spv backup to a user-chosen path."""
        path = filedialog.asksaveasfilename(parent=self.app, title="导出加密备份", defaultextension=".spv",
                                             initialfile="SecurePassGen_backup.spv",
                                             filetypes=[("SecurePassGen 加密备份", "*.spv")])
        if not path:
            return
        try:
            self.app.vault.export_backup(path)
            self.app.toast.show("加密备份已导出", "success")
        except Exception as exc:
            show_error(self.app, "导出失败", str(exc))

    def _clear_vault(self) -> None:
        """Ask for the master password, then permanently clear every stored entry."""
        pw = AskPasswordDialog.ask(self.app, "确认清空密码库",
                                   "此操作将永久删除全部密码条目！请输入当前主密码以继续：",
                                   ok_text="验证", kind="danger")
        if not pw:
            return
        self.app.run_bg(lambda: self.app.vault.verify_master(pw), self._on_clear_vault_verified)

    def _on_clear_vault_verified(self, ok: bool) -> None:
        """Run the final confirmation and clear the vault once the password is verified."""
        if not ok:
            show_error(self.app, "验证失败", "主密码错误，已取消操作。")
            return
        if ask_yes_no(self.app, "最终确认", "确定永久清空所有密码记录？此操作不可撤销！", kind="danger"):
            self.app.vault.clear()
            self.app.vault_changed()
            self.app.toast.show("密码库已清空", "warning")
