"""Password generator page: unified lightweight card + session history."""

from __future__ import annotations

import time

import customtkinter as ctk

from ...core.generator import (PassphraseOptions, PasswordOptions, generate_passphrase, generate_password,
                               generate_pin)
from ..theme import C, mono
from ..widgets import Card, StrengthMeter, button, checkbox, divider, entry, label, segmented
from . import Page

MODES = {"随机密码": "random", "易记口令": "phrase", "PIN 码": "pin"}
MODE_NAMES = {v: k for k, v in MODES.items()}
SEPARATORS = {"短横 -": "-", "下划线 _": "_", "点 .": ".", "空格": " ", "无": ""}
PRESETS = [
    ("通用 16 位", dict(gen_length=16, gen_upper=True, gen_lower=True, gen_digits=True, gen_symbols=True,
                      gen_exclude_ambiguous=False)),
    ("高强 24 位", dict(gen_length=24, gen_upper=True, gen_lower=True, gen_digits=True, gen_symbols=True,
                      gen_exclude_ambiguous=False)),
    ("超强 32 位", dict(gen_length=32, gen_upper=True, gen_lower=True, gen_digits=True, gen_symbols=True,
                      gen_exclude_ambiguous=False)),
    ("易读无符号", dict(gen_length=16, gen_upper=True, gen_lower=True, gen_digits=True, gen_symbols=False,
                     gen_exclude_ambiguous=True)),
]
MAX_HISTORY = 30
DEFAULT_SEPARATOR = "-"
RANDOM_LENGTH_RANGE = (4, 128)
PHRASE_WORDS_RANGE = (3, 10)
PIN_LENGTH_RANGE = (4, 12)
CHECKBOX_COLUMNS = 3
OPTS_DEBOUNCE_MS = 120
PULSE_MS = 260
HISTORY_DISPLAY_MAX = 22
HISTORY_TRUNCATE_AT = 20


class GeneratorPage(Page):
    """Password / passphrase / PIN generator with an in-memory session history."""

    def __init__(self, master, app):
        super().__init__(master, app)
        s = app.settings
        self._job = None
        self._history: list[tuple[str, float]] = []

        self.setup_header("密码生成器", "基于系统 CSPRNG 密码学安全随机数 · 生成结果仅保存在内存中")
        self.grid_columnconfigure(0, weight=3)
        self.grid_columnconfigure(1, weight=2, minsize=250)
        self.grid_rowconfigure(1, weight=1)

        self._build_main_card(s)
        self._build_history_card()

        self._mode_changed(initial=True)
        self.bind("<Destroy>", self._on_gen_destroy, add="+")

    # ── layout builders ──
    def _build_main_card(self, s) -> None:
        """Build the unified generator card: output row, strength meter, actions, options."""
        main = Card(self, pad=18)
        main.grid(row=1, column=0, sticky="nsew", padx=(24, 12), pady=(0, 22))

        self.mode_var = ctk.StringVar(value=MODE_NAMES.get(s.gen_mode, "随机密码"))
        segmented(main.body, list(MODES), command=lambda _: self._mode_changed(), variable=self.mode_var).pack(
            anchor="w")

        self._build_output_row(main.body)

        self.pw_var.trace_add("write", lambda *_: self.meter.set(self.pw_var.get()))
        self.meter = StrengthMeter(main.body)
        self.meter.pack(fill="x", pady=(12, 0))

        self._build_action_row(main.body)

        divider(main.body, pady=(16, 14))
        label(main.body, "生成选项", 13, weight="bold").pack(anchor="w", pady=(0, 10))
        opt_host = ctk.CTkFrame(main.body, fg_color="transparent")
        opt_host.pack(fill="both", expand=True)
        self.frames = {
            "random": self._build_random(opt_host),
            "phrase": self._build_phrase(opt_host),
            "pin": self._build_pin(opt_host),
        }

    def _build_output_row(self, parent) -> None:
        """Build the output entry plus the inline regenerate button."""
        self.pw_var = ctk.StringVar()
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", pady=(14, 0))
        self.out_entry = entry(row, textvariable=self.pw_var, height=48, font=mono(19))
        self.out_entry.pack(side="left", fill="x", expand=True)
        button(row, "⟳", self.generate, "secondary", width=48, height=48, size=18).pack(side="left", padx=(8, 0))

    def _build_action_row(self, parent) -> None:
        """Build the regenerate / copy / save-to-vault action row."""
        act = ctk.CTkFrame(parent, fg_color="transparent")
        act.pack(fill="x", pady=(12, 0))
        button(act, "⚡ 重新生成", self.generate, width=116).pack(side="left")
        button(act, "📋 复制", self.copy, "secondary", width=92).pack(side="left", padx=8)
        button(act, "💾 存入密码库", self.save_to_vault, "secondary", width=122).pack(side="left")
        label(act, "Ctrl+G 生成 · Ctrl+Shift+C 复制", 11, "text3").pack(side="right")

    def _build_history_card(self) -> None:
        """Build the session-history card (wiped on lock)."""
        hist = Card(self, "会话历史", "锁定后自动清空", pad=16)
        hist.grid(row=1, column=1, sticky="nsew", padx=(0, 24), pady=(0, 22))
        button(hist.head, "清空", self._clear_history, "ghost", width=48, height=26, size=11).pack(side="right")
        self.hist_frame = ctk.CTkScrollableFrame(hist.body, fg_color="transparent")
        self.hist_frame.pack(fill="both", expand=True)
        self.hist_empty = label(self.hist_frame, "暂无生成记录", 12, "text3")
        self.hist_empty.pack(pady=36)

    # ── option builders ──
    def _slider_row(self, parent, text, var, lo, hi, on_change):
        """Build a labeled slider bound to `var`, reporting integer changes via `on_change`."""
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", pady=(0, 6))
        label(row, text, 12, "text2").pack(side="left")
        val = label(row, str(var.get()), 15, "primary", weight="bold", width=38)
        val.pack(side="right")

        def changed(v):
            iv = int(float(v))
            if iv != var.get() or val.cget("text") != str(iv):
                var.set(iv)
                val.configure(text=str(iv))
                on_change()

        sl = ctk.CTkSlider(parent, from_=lo, to=hi, number_of_steps=hi - lo, command=changed,
                           button_color=C["primary"], button_hover_color=C["primary_h"],
                           progress_color=C["primary"], fg_color=C["card2"])
        sl.set(var.get())
        sl.pack(fill="x", pady=(0, 12))
        return sl, val

    def _build_random(self, parent):
        """Build the random-password option frame (length, classes, custom/exclude, presets)."""
        s = self.app.settings
        fr = ctk.CTkFrame(parent, fg_color="transparent")
        self.v_len = ctk.IntVar(value=s.gen_length)
        self.len_slider, self.len_label = self._slider_row(
            fr, "密码长度", self.v_len, *RANDOM_LENGTH_RANGE, self._opts_changed)
        self.v_up = ctk.BooleanVar(value=s.gen_upper)
        self.v_lo = ctk.BooleanVar(value=s.gen_lower)
        self.v_di = ctk.BooleanVar(value=s.gen_digits)
        self.v_sy = ctk.BooleanVar(value=s.gen_symbols)
        self.v_amb = ctk.BooleanVar(value=s.gen_exclude_ambiguous)
        self._build_random_boxes(fr)
        self._build_random_custom(fr)
        self._build_presets_row(fr)
        return fr

    def _build_random_boxes(self, parent) -> None:
        """Build the character-class checkbox grid."""
        boxes = ctk.CTkFrame(parent, fg_color="transparent")
        boxes.pack(fill="x")
        items = (("大写 A-Z", self.v_up), ("小写 a-z", self.v_lo), ("数字 0-9", self.v_di),
                 ("符号 !@#", self.v_sy), ("排除易混淆 0O1lI", self.v_amb))
        for i, (t, v) in enumerate(items):
            checkbox(boxes, t, v, self._opts_changed).grid(row=i // CHECKBOX_COLUMNS, column=i % CHECKBOX_COLUMNS,
                                                           sticky="w", padx=(0, 16), pady=4)

    def _build_random_custom(self, parent) -> None:
        """Build the extra-character and excluded-character inputs."""
        r2 = ctk.CTkFrame(parent, fg_color="transparent")
        r2.pack(fill="x", pady=(10, 0))
        self.v_custom = ctk.StringVar(value=self.app.settings.gen_custom)
        self.v_excl = ctk.StringVar(value=self.app.settings.gen_exclude)
        label(r2, "额外字符", 12, "text2").pack(side="left")
        entry(r2, width=116, textvariable=self.v_custom, height=32).pack(side="left", padx=(8, 16))
        label(r2, "排除字符", 12, "text2").pack(side="left")
        entry(r2, width=116, textvariable=self.v_excl, height=32).pack(side="left", padx=(8, 0))
        self.v_custom.trace_add("write", lambda *_: self._opts_changed())
        self.v_excl.trace_add("write", lambda *_: self._opts_changed())

    def _build_presets_row(self, parent) -> None:
        """Build the quick-preset button row."""
        pr = ctk.CTkFrame(parent, fg_color="transparent")
        pr.pack(fill="x", pady=(12, 0))
        label(pr, "快速预设", 12, "text2").pack(side="left", padx=(0, 8))
        for name, vals in PRESETS:
            button(pr, name, lambda v=vals: self._apply_preset(v), "secondary", height=28, size=11).pack(
                side="left", padx=(0, 6))

    def _build_phrase(self, parent):
        """Build the memorable-passphrase option frame."""
        s = self.app.settings
        fr = ctk.CTkFrame(parent, fg_color="transparent")
        self.v_words = ctk.IntVar(value=s.phrase_words)
        self._slider_row(fr, "单词数量", self.v_words, *PHRASE_WORDS_RANGE, self._opts_changed)
        row = ctk.CTkFrame(fr, fg_color="transparent")
        row.pack(fill="x")
        label(row, "分隔符", 12, "text2").pack(side="left", padx=(0, 8))
        cur = next((k for k, v in SEPARATORS.items() if v == s.phrase_separator), "短横 -")
        self.v_sep = ctk.StringVar(value=cur)
        segmented(row, list(SEPARATORS), command=lambda _: self._opts_changed(), variable=self.v_sep).pack(side="left")
        self.v_cap = ctk.BooleanVar(value=s.phrase_capitalize)
        self.v_num = ctk.BooleanVar(value=s.phrase_number)
        r2 = ctk.CTkFrame(fr, fg_color="transparent")
        r2.pack(fill="x", pady=(12, 0))
        checkbox(r2, "首字母大写", self.v_cap, self._opts_changed).pack(side="left", padx=(0, 18))
        checkbox(r2, "附加数字", self.v_num, self._opts_changed).pack(side="left")
        label(fr, "由可发音音节组成，兼顾安全性与人工抄写记忆。", 11, "text3").pack(anchor="w", pady=(12, 0))
        return fr

    def _build_pin(self, parent):
        """Build the PIN option frame."""
        fr = ctk.CTkFrame(parent, fg_color="transparent")
        self.v_pin = ctk.IntVar(value=self.app.settings.pin_length)
        self._slider_row(fr, "PIN 长度", self.v_pin, *PIN_LENGTH_RANGE, self._opts_changed)
        label(fr, "自动排除 000000、123456 等全相同 / 连续弱数字组合。", 11, "text3").pack(anchor="w")
        return fr

    # ── logic ──
    @property
    def mode(self) -> str:
        """Current generation mode key ("random" | "phrase" | "pin")."""
        return MODES.get(self.mode_var.get(), "random")

    def _on_gen_destroy(self, ev=None):
        """Cancel the pending option-apply job when the page is destroyed."""
        if ev is not None and ev.widget is not self:
            return
        if self._job:
            try:
                self.after_cancel(self._job)
            except Exception:
                pass
            self._job = None

    def on_shortcut(self, action: str) -> None:
        """Handle global keyboard shortcuts routed by the shell."""
        if action == "generate":
            self.generate()
        elif action == "copy_primary":
            self.copy()

    def _mode_changed(self, initial=False):
        """Show the option frame of the active mode and regenerate."""
        for fr in self.frames.values():
            fr.pack_forget()
        self.frames[self.mode].pack(fill="both", expand=True)
        self.app.settings.gen_mode = self.mode
        self.generate(record=not initial)

    def _apply_preset(self, vals: dict) -> None:
        """Apply one quick preset to the random-password options."""
        self.v_len.set(vals["gen_length"])
        self.len_slider.set(vals["gen_length"])
        self.len_label.configure(text=str(vals["gen_length"]))
        self.v_up.set(vals["gen_upper"])
        self.v_lo.set(vals["gen_lower"])
        self.v_di.set(vals["gen_digits"])
        self.v_sy.set(vals["gen_symbols"])
        self.v_amb.set(vals["gen_exclude_ambiguous"])
        self._opts_changed()

    def _opts_changed(self) -> None:
        """Debounce option edits before they are persisted."""
        if self._job:
            self.after_cancel(self._job)
        self._job = self.after(OPTS_DEBOUNCE_MS, self._apply_opts)

    def _apply_opts(self) -> None:
        """Persist the current option widgets into settings and regenerate."""
        self._job = None
        s = self.app.settings
        s.gen_length, s.gen_upper, s.gen_lower = self.v_len.get(), self.v_up.get(), self.v_lo.get()
        s.gen_digits, s.gen_symbols, s.gen_exclude_ambiguous = self.v_di.get(), self.v_sy.get(), self.v_amb.get()
        s.gen_custom, s.gen_exclude = self.v_custom.get(), self.v_excl.get()
        s.phrase_words, s.phrase_separator = self.v_words.get(), SEPARATORS.get(self.v_sep.get(), DEFAULT_SEPARATOR)
        s.phrase_capitalize, s.phrase_number, s.pin_length = self.v_cap.get(), self.v_num.get(), self.v_pin.get()
        s.save()
        self.generate(record=False)

    def password_options(self) -> PasswordOptions:
        """Collect the random-password widgets into a `PasswordOptions` value."""
        return PasswordOptions(length=self.v_len.get(), upper=self.v_up.get(), lower=self.v_lo.get(),
                               digits=self.v_di.get(), symbols=self.v_sy.get(), exclude_ambiguous=self.v_amb.get(),
                               custom=self.v_custom.get(), exclude=self.v_excl.get())

    def generate(self, record: bool = True) -> None:
        """Generate a new secret for the active mode, optionally recording the previous one."""
        try:
            pw = self._generate_value()
        except ValueError as exc:
            self.app.toast.show(str(exc), "warning")
            return
        prev = self.pw_var.get()
        if record and prev:
            self._push_history(prev)
        self.pw_var.set(pw)
        if prev:
            self.out_entry.pulse_border(C["primary"], duration_ms=PULSE_MS)

    def _generate_value(self) -> str:
        """Produce the secret for the current mode; raises `ValueError` on invalid options."""
        if self.mode == "random":
            return generate_password(self.password_options())
        if self.mode == "phrase":
            return generate_passphrase(PassphraseOptions(self.v_words.get(),
                                                        SEPARATORS.get(self.v_sep.get(), DEFAULT_SEPARATOR),
                                                        self.v_cap.get(), self.v_num.get()))
        return generate_pin(self.v_pin.get())

    def _push_history(self, pw: str) -> None:
        """Record `pw` at the top of the session history (newest first, deduplicated)."""
        if self._history and self._history[0][0] == pw:
            return
        self._history.insert(0, (pw, time.time()))
        del self._history[MAX_HISTORY:]
        self._render_history()

    def _render_history(self) -> None:
        """Redraw the whole session-history list."""
        for w in self.hist_frame.winfo_children():
            w.destroy()
        if not self._history:
            self.hist_empty = label(self.hist_frame, "暂无生成记录", 12, "text3")
            self.hist_empty.pack(pady=36)
            return
        for idx, (pw, ts) in enumerate(self._history):
            if idx > 0:
                divider(self.hist_frame, pady=(2, 2))
            self._build_history_row(pw, ts)

    def _build_history_row(self, pw: str, ts: float) -> None:
        """Append a single history row (truncated secret, timestamp, copy button)."""
        row = ctk.CTkFrame(self.hist_frame, fg_color="transparent")
        row.pack(fill="x", pady=2)
        shown = pw if len(pw) <= HISTORY_DISPLAY_MAX else pw[:HISTORY_TRUNCATE_AT] + "…"
        ctk.CTkLabel(row, text=shown, font=mono(12), text_color=C["text"], anchor="w").pack(
            side="left", fill="x", expand=True, padx=4, pady=4)
        label(row, time.strftime("%H:%M:%S", time.localtime(ts)), 10, "text3").pack(side="left", padx=(0, 4))
        button(row, "复制", lambda p=pw: self.app.clipboard_guard.copy(p), "ghost", width=44, height=26,
               size=11).pack(side="right")

    def _clear_history(self) -> None:
        """Drop every session-history entry (called by the shell on lock)."""
        self._history.clear()
        self._render_history()

    def copy(self) -> None:
        """Copy the current secret through the auto-clearing clipboard guard."""
        pw = self.pw_var.get()
        self.app.clipboard_guard.copy(pw)
        if pw:
            self._push_history(pw)

    def save_to_vault(self) -> None:
        """Open the entry dialog pre-filled with the current secret."""
        from ..dialogs import EntryDialog
        pw = self.pw_var.get()
        if not pw:
            self.app.toast.show("请先生成密码", "warning")
            return
        EntryDialog(self.app, password=pw)

    def focus_default(self) -> None:
        """Focus the output entry when the page becomes visible."""
        self.out_entry.focus_set()
