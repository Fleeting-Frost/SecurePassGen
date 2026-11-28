"""Mouse-entropy password page."""

from __future__ import annotations

import colorsys
from collections import deque

import customtkinter as ctk

from ...core.generator import EntropyPool, PasswordOptions
from ..animator import animate, animate_color, cancel_anim, lerp, resolve_color
from ..theme import C, mono, pick
from ..widgets import Card, StrengthMeter, button, checkbox, entry, label
from . import Page

TARGET_BITS = 320
MAX_DOTS = 220
HUE_STEP = 0.006
TRACE_SATURATION = 0.7
TRACE_VALUE = 1.0
DOT_RADIUS = 3
TRACE_WIDTH = 3
BAR_ANIM_MS = 110
READY_COLOR_ANIM_MS = 220
LENGTH_MIN = 8
LENGTH_MAX = 64
LENGTH_STEPS = 56
DEFAULT_LENGTH = 24
CHAR_SETS = (("A-Z", "upper"), ("a-z", "lower"), ("0-9", "digits"), ("!@#", "symbols"))


class EntropyPage(Page):
    """Mouse-trajectory entropy pool feeding the password generator."""

    def __init__(self, master, app):
        super().__init__(master, app)
        self.pool = EntropyPool(target_bits=TARGET_BITS)
        self._dots: deque = deque()
        self._hue = 0.0
        self._last = None
        self._recording = False
        self._bar_val = 0.0
        self._ready_anim = False

        self.setup_header("轨迹熵生成", "在下方画布按住鼠标左键拖动，采集轨迹坐标与纳秒级时间抖动作为附加熵源")
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        canvas_card = Card(self, pad=12)
        canvas_card.grid(row=1, column=0, sticky="nsew", padx=24, pady=(0, 12))
        self._build_canvas(canvas_card)

        bottom = Card(self, pad=16)
        bottom.grid(row=2, column=0, sticky="ew", padx=24, pady=(0, 22))
        self._build_options(bottom)
        self._build_output(bottom)

    # ── construction ─────────────────────────────────────────────
    def _build_canvas(self, card: Card) -> None:
        """Build the entropy drawing canvas with its progress bar."""
        self.canvas = ctk.CTkCanvas(card.body, highlightthickness=0, bg=pick(C["input"]), cursor="crosshair")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_move)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Configure>", lambda e: self._draw_hint())
        self.app.on_theme_change(self._retheme)

        prog = ctk.CTkFrame(card.body, fg_color="transparent")
        prog.pack(fill="x", pady=(10, 0))
        self.bar = ctk.CTkProgressBar(prog, height=8, corner_radius=4, progress_color=C["primary"],
                                      fg_color=C["card2"])
        self.bar.pack(side="left", fill="x", expand=True)
        self.bar.set(0)
        self.prog_lbl = label(prog, self._progress_text(), 11, "text2", width=150)
        self.prog_lbl.pack(side="left", padx=(12, 0))
        button(prog, "重置", self.reset, "ghost", width=60, height=28, size=11).pack(side="left")

    def _build_options(self, card: Card) -> None:
        """Build the length slider, charset toggles and the generate button."""
        opts = ctk.CTkFrame(card.body, fg_color="transparent")
        opts.pack(fill="x")
        label(opts, "长度", 12, "text2").pack(side="left")
        self.v_len = ctk.IntVar(value=DEFAULT_LENGTH)
        self.len_lbl = label(opts, str(DEFAULT_LENGTH), 14, "primary", weight="bold", width=32)
        self.len_slider = ctk.CTkSlider(
            opts, from_=LENGTH_MIN, to=LENGTH_MAX, number_of_steps=LENGTH_STEPS, width=180,
            command=lambda v: (self.v_len.set(int(v)), self.len_lbl.configure(text=str(int(v)))),
            button_color=C["primary"], progress_color=C["primary"], fg_color=C["card2"])
        self.len_slider.set(DEFAULT_LENGTH)
        self.len_slider.pack(side="left", padx=8)
        self.len_lbl.pack(side="left", padx=(0, 16))
        self.vars = {
            "upper": ctk.BooleanVar(value=True),
            "lower": ctk.BooleanVar(value=True),
            "digits": ctk.BooleanVar(value=True),
            "symbols": ctk.BooleanVar(value=True),
        }
        for text, key in CHAR_SETS:
            checkbox(opts, text, self.vars[key]).pack(side="left", padx=(0, 12))
        self.gen_btn = button(opts, "⚡ 生成密码", self.generate, width=120, state="disabled")
        self.gen_btn.pack(side="right")

    def _build_output(self, card: Card) -> None:
        """Build the generated-password field with copy/save actions and strength meter."""
        out = ctk.CTkFrame(card.body, fg_color="transparent")
        out.pack(fill="x", pady=(12, 0))
        self.pw_var = ctk.StringVar()
        entry(out, textvariable=self.pw_var, height=42, font=mono(17)).pack(side="left", fill="x", expand=True)
        button(out, "📋 复制", lambda: self.app.clipboard_guard.copy(self.pw_var.get()), "secondary",
               width=90, height=42).pack(side="left", padx=(8, 0))
        button(out, "💾 保存", self.save, "secondary", width=90, height=42).pack(side="left", padx=(8, 0))
        self.meter = StrengthMeter(card.body, compact=True)
        self.meter.pack(fill="x", pady=(10, 0))
        self.pw_var.trace_add("write", lambda *_: self.meter.set(self.pw_var.get()))

    # ── canvas ───────────────────────────────────────────────────
    def _retheme(self) -> None:
        self.canvas.configure(bg=pick(C["input"]))
        self._draw_hint()

    def _draw_hint(self) -> None:
        self.canvas.delete("hint")
        if self.pool.samples == 0:
            w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
            self.canvas.create_text(w / 2, h / 2, text="🖱  按住鼠标左键在此区域内拖动以开始录制", tags="hint",
                                    fill=pick(C["text3"]), font=("Microsoft YaHei UI", 14))

    def _on_press(self, ev) -> None:
        self._recording = True
        self._last = (ev.x, ev.y)
        self._on_move(ev)

    def _on_release(self, _ev) -> None:
        self._recording = False
        self._last = None

    def _on_move(self, ev) -> None:
        if not self._recording:
            return
        if not self.pool.feed(ev.x, ev.y):
            return
        if self.pool.samples == 1:
            self.canvas.delete("hint")
        color = self._next_trace_color()
        if self._last:
            self._dots.append(self.canvas.create_line(*self._last, ev.x, ev.y, fill=color, width=TRACE_WIDTH,
                                                      capstyle="round"))
        self._dots.append(self.canvas.create_oval(ev.x - DOT_RADIUS, ev.y - DOT_RADIUS,
                                                  ev.x + DOT_RADIUS, ev.y + DOT_RADIUS,
                                                  fill=color, outline=""))
        self._last = (ev.x, ev.y)
        self._trim_dots()
        self._animate_bar()
        self.prog_lbl.configure(text=self._progress_text())
        self._maybe_mark_ready()

    def _next_trace_color(self) -> str:
        """Advance the rainbow hue and return the next trace color."""
        self._hue = (self._hue + HUE_STEP) % 1.0
        r, g, b = colorsys.hsv_to_rgb(self._hue, TRACE_SATURATION, TRACE_VALUE)
        return f"#{int(r * 255):02x}{int(g * 255):02x}{int(b * 255):02x}"

    def _trim_dots(self) -> None:
        """Drop the oldest trail segments once the dot budget is exceeded."""
        while len(self._dots) > MAX_DOTS:
            self.canvas.delete(self._dots.popleft())

    def _animate_bar(self) -> None:
        start_v = self._bar_val
        target_v = self.pool.progress

        def step_bar(p: float) -> None:
            self._bar_val = lerp(start_v, target_v, p)
            self.bar.set(self._bar_val)

        animate(self, "entropy_bar", BAR_ANIM_MS, step_bar, easing="cubic_out")

    def _progress_text(self) -> str:
        """Progress label text: collected bits plus a check mark once ready."""
        return f"{min(self.pool.bits, TARGET_BITS):.0f} / {TARGET_BITS} bits" + (" ✓" if self.pool.ready else "")

    def _maybe_mark_ready(self) -> None:
        """Enable generation and tint the bar once the entropy target is reached."""
        if self.pool.ready and not self._ready_anim:
            self._ready_anim = True
            self.gen_btn.configure(state="normal")
            animate_color(
                self,
                "entropy_col",
                C["primary"],
                C["success"],
                lambda c: self.bar.configure(progress_color=c),
                duration_ms=READY_COLOR_ANIM_MS,
                on_done=lambda: self.winfo_exists() and self.bar.configure(progress_color=C["success"]),
            )

    def reset(self) -> None:
        cancel_anim(self, "entropy_bar")
        cancel_anim(self, "entropy_col")
        self._recording = False
        self._bar_val = 0.0
        self._ready_anim = False
        self.pool.reset()
        self.canvas.delete("all")
        self._dots.clear()
        self._last = None
        self.bar.set(0)
        self.bar.configure(progress_color=C["primary"])
        self.prog_lbl.configure(text=self._progress_text())
        self.gen_btn.configure(state="disabled")
        self._draw_hint()

    # ── generation ───────────────────────────────────────────────
    def generate(self) -> None:
        charset = PasswordOptions(upper=self.vars["upper"].get(), lower=self.vars["lower"].get(),
                                  digits=self.vars["digits"].get(),
                                  symbols=self.vars["symbols"].get()).charset()
        if not charset:
            self.app.toast.show("请至少选择一种字符类型", "warning")
            return
        self.pw_var.set(self.pool.generate(self.v_len.get(), charset))
        self.reset()
        self.app.toast.show("已生成，熵池已重置，可继续采集", "success")

    def save(self) -> None:
        from ..dialogs import EntryDialog
        if not self.pw_var.get():
            self.app.toast.show("请先生成密码", "warning")
            return
        EntryDialog(self.app, password=self.pw_var.get())
