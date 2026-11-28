"""Security health center: single compact overview bar + flat risk rows."""

from __future__ import annotations

import time

import customtkinter as ctk

from ...core.generator import PasswordOptions, generate_password
from ...core.vault import OLD_PASSWORD_DAYS, Entry, HealthReport
from ..animator import animate, cancel_anim, lerp
from ..dialogs import EntryDialog, ask_yes_no
from ..theme import C, pick
from ..widgets import Card, button, divider, label, segmented
from . import Page

FILTERS = ("全部问题", "弱密码", "重复密码", "超龄密码")
KPI_DEFS = [
    ("total", "密码总数", "text", "全部问题"),
    ("weak", "弱密码", "danger", "弱密码"),
    ("reused", "重复密码", "warning", "重复密码"),
    ("old", "超龄密码", "primary", "超龄密码"),
]

GAUGE_SIZE = 96
GAUGE_PAD = 10
GAUGE_TRACK_WIDTH = 9
GAUGE_ARC_PER_SCORE = 3.6
GAUGE_GOOD_SCORE = 80
GAUGE_WARN_SCORE = 50
VERDICT_EXCELLENT_SCORE = 90
VERDICT_GOOD_SCORE = 70
METRIC_ANIM_MS = 360
SECONDS_PER_DAY = 86400
QUICK_FIX_LENGTH = 20


class HealthPage(Page):
    """Security overview: health score gauge, KPI counters and per-entry risk list."""

    def __init__(self, master, app):
        super().__init__(master, app)
        self._rev = -1
        self._report = HealthReport()
        self._filter = "全部问题"
        self._anim_score = 0.0

        hdr = self.setup_header("安全中心", f"自动检测弱密码、重复密码与超过 {OLD_PASSWORD_DAYS} 天未更新的密码",
                                with_actions=True)
        button(hdr, "🔄 重新扫描", self.refresh, "secondary", width=110, height=32).pack()

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)

        # ── Single compact horizontal overview card ──
        summary = Card(self, pad=16)
        summary.grid(row=1, column=0, sticky="ew", padx=24, pady=(0, 12))
        self._build_overview(summary)

        # ── Filter bar ──
        fbar_card = Card(self, pad=10)
        fbar_card.grid(row=2, column=0, sticky="ew", padx=24, pady=(0, 12))
        self._build_filter_bar(fbar_card)

        # ── Issue list card ──
        list_card = Card(self, pad=12)
        list_card.grid(row=3, column=0, sticky="nsew", padx=24, pady=(0, 22))
        self.scroll = ctk.CTkScrollableFrame(list_card.body, fg_color="transparent")
        self.scroll.pack(fill="both", expand=True)

        app.on_theme_change(self._retheme)

    # ── construction ─────────────────────────────────────────────
    def _build_overview(self, card: Card) -> None:
        """Build the gauge, verdict text and clickable KPI counters."""
        srow = ctk.CTkFrame(card.body, fg_color="transparent")
        srow.pack(fill="x")

        self.gauge = ctk.CTkCanvas(srow, width=GAUGE_SIZE, height=GAUGE_SIZE, highlightthickness=0,
                                   bg=pick(C["card"]))
        self.gauge.pack(side="left")

        stxt = ctk.CTkFrame(srow, fg_color="transparent")
        stxt.pack(side="left", padx=(14, 20))
        self.verdict = label(stxt, "安全评分", 16, weight="bold", anchor="w")
        self.verdict.pack(anchor="w")
        self.verdict_sub = label(stxt, "正在分析密码库…", 12, "text2", anchor="w", justify="left", wraplength=210)
        self.verdict_sub.pack(anchor="w", pady=(4, 0))

        ctk.CTkFrame(srow, width=1, fg_color=C["border"], corner_radius=0).pack(side="left", fill="y", padx=(0, 14))

        metrics = ctk.CTkFrame(srow, fg_color="transparent")
        metrics.pack(side="left", fill="both", expand=True)
        metrics.grid_columnconfigure((0, 1, 2, 3), weight=1)
        self.kpi_vals = {}
        for idx, (key, title_txt, color_key, tab_name) in enumerate(KPI_DEFS):
            cell = ctk.CTkFrame(metrics, fg_color="transparent", cursor="hand2")
            cell.grid(row=0, column=idx, sticky="nsew", padx=6)
            t_lbl = label(cell, title_txt, 12, "text2")
            t_lbl.pack(anchor="w", pady=(10, 0))
            v = label(cell, "0", 26, color_key, weight="bold")
            v.pack(anchor="w", pady=(4, 6))
            self.kpi_vals[key] = v
            for w in (cell, t_lbl, v):
                w.bind("<Button-1>", lambda e, t=tab_name: self._select_tab(t))

    def _build_filter_bar(self, card: Card) -> None:
        """Build the risk-category segmented control and the issue-count hint."""
        fbar = ctk.CTkFrame(card.body, fg_color="transparent")
        fbar.pack(fill="x")
        self.tab_var = ctk.StringVar(value="全部问题")
        segmented(fbar, list(FILTERS), command=self._on_tab, variable=self.tab_var).pack(side="left")
        self.list_hint = label(fbar, "", 11, "text3")
        self.list_hint.pack(side="right", padx=(0, 6))

    # ── lifecycle ────────────────────────────────────────────────
    def _retheme(self) -> None:
        cancel_anim(self, "health_gauge")
        self.gauge.configure(bg=pick(C["card"]))
        self._draw_gauge(self._report.score)

    def on_show(self) -> None:
        if self._rev != self.app.vault.revision:
            self.refresh()

    def on_page_enter(self) -> None:
        self._animate_metrics()

    def on_vault_changed(self) -> None:
        if self.app.vault.is_unlocked:
            self.refresh()

    # ── filter ───────────────────────────────────────────────────
    def _select_tab(self, tab: str) -> None:
        self.tab_var.set(tab)
        self._on_tab(tab)

    def _on_tab(self, tab: str) -> None:
        self._filter = tab
        self._render_list()

    def _filter_shows(self, category: str) -> bool:
        """Whether the active filter includes the given risk category."""
        return self._filter in ("全部问题", category)

    # ── metrics ──────────────────────────────────────────────────
    def _set_kpis(self, total: int, weak: int, reused: int, old: int) -> None:
        """Write the four KPI counters directly (no animation)."""
        self.kpi_vals["total"].configure(text=str(total))
        self.kpi_vals["weak"].configure(text=str(weak))
        self.kpi_vals["reused"].configure(text=str(reused))
        self.kpi_vals["old"].configure(text=str(old))

    def _metric_targets(self) -> dict[str, int]:
        """KPI counters and score used as animation targets."""
        r = self._report
        return {
            "total": r.total,
            "weak": len(r.weak),
            "reused": r.reused_count,
            "old": len(r.old),
        }

    def _animate_metrics(self) -> None:
        targets = self._metric_targets()
        target_score = self._report.score

        def step(p: float) -> None:
            self._anim_score = lerp(0.0, float(target_score), p)
            self._draw_gauge(round(self._anim_score))
            for k, tgt in targets.items():
                self.kpi_vals[k].configure(text=str(round(lerp(0.0, float(tgt), p))))

        animate(self, "health_gauge", METRIC_ANIM_MS, step, easing="cubic_out")

    def refresh(self) -> None:
        if not self.app.vault.is_unlocked:
            return
        self._rev = self.app.vault.revision
        self._report = self.app.vault.health()
        r = self._report

        self._set_kpis(r.total, len(r.weak), r.reused_count, len(r.old))
        self._animate_metrics()
        self._apply_verdict(r)
        self._render_list()

    def _apply_verdict(self, r: HealthReport) -> None:
        """Set the verdict headline and explanation for the current report."""
        if r.total == 0:
            self.verdict.configure(text="暂无数据", text_color=C["text"])
            self.verdict_sub.configure(text="添加密码后即可获得实时健康度评分。")
        elif r.score >= VERDICT_EXCELLENT_SCORE and not (r.weak or r.reused or r.old):
            self.verdict.configure(text="防护极佳", text_color=C["success"])
            self.verdict_sub.configure(text=f"共 {r.total} 条密码，全部符合安全标准。")
        elif r.score >= VERDICT_GOOD_SCORE:
            self.verdict.configure(text="总体良好", text_color=C["warning"])
            self.verdict_sub.configure(text="存在少量可优化项，建议逐项加固。")
        else:
            self.verdict.configure(text="存在安全风险", text_color=C["danger"])
            self.verdict_sub.configure(text="发现弱密码或重复密码，建议尽快替换。")

    def _draw_gauge(self, score: int) -> None:
        c = self.gauge
        c.delete("all")
        color = "#10B981" if score >= GAUGE_GOOD_SCORE else ("#F59E0B" if score >= GAUGE_WARN_SCORE else "#EF4444")
        track = pick(C["card2"])
        pad = GAUGE_PAD
        w = int(c.cget("width"))
        c.create_oval(pad, pad, w - pad, w - pad, outline=track, width=GAUGE_TRACK_WIDTH)
        if score >= 100:
            c.create_oval(pad, pad, w - pad, w - pad, outline=color, width=GAUGE_TRACK_WIDTH)
        elif score > 0:
            c.create_arc(pad, pad, w - pad, w - pad, start=90, extent=-GAUGE_ARC_PER_SCORE * score,
                         style="arc", outline=color, width=GAUGE_TRACK_WIDTH)
        c.create_text(w / 2, w / 2 - 6, text=str(score), fill=color, font=("Microsoft YaHei UI", 20, "bold"))
        c.create_text(w / 2, w / 2 + 18, text="安全分", fill=pick(C["text3"]), font=("Microsoft YaHei UI", 9))

    # ── issue list ───────────────────────────────────────────────
    def _render_list(self) -> None:
        for w in self.scroll.winfo_children():
            w.destroy()
        r = self._report
        if r.total == 0:
            label(self.scroll, "🗄  密码库暂无记录，前往「密码库」添加账号后即可开始体检。", 13, "text2").pack(pady=40)
            self.list_hint.configure(text="")
            return

        issues = self._issue_count()
        self.list_hint.configure(text=f"共 {issues} 项待处理" if issues else "当前分类无风险项")

        show_weak = self._filter_shows("弱密码") and r.weak
        show_reused = self._filter_shows("重复密码") and r.reused
        show_old = self._filter_shows("超龄密码") and r.old

        if not (show_weak or show_reused or show_old):
            label(self.scroll, "🛡️  当前视图没有发现安全隐患，继续保持良好的密码习惯！", 14, "success",
                  weight="bold").pack(pady=48)
            return

        if show_weak:
            self._render_weak(r)
        if show_reused:
            if show_weak:
                divider(self.scroll, pady=(12, 10))
            self._render_reused(r)
        if show_old:
            if show_weak or show_reused:
                divider(self.scroll, pady=(12, 10))
            self._render_old(r)

    def _issue_count(self) -> int:
        """Number of entries shown for the active filter."""
        r = self._report
        return (len(r.weak) if self._filter_shows("弱密码") else 0) + \
               (r.reused_count if self._filter_shows("重复密码") else 0) + \
               (len(r.old) if self._filter_shows("超龄密码") else 0)

    def _render_weak(self, r: HealthReport) -> None:
        """Render the weak-password section."""
        label(self.scroll, f"⚠️  弱密码 ({len(r.weak)})  ·  熵值低于 40 bits 或常见密码",
              13, "danger", weight="bold").pack(anchor="w", padx=4, pady=(4, 6))
        for e, s in r.weak:
            self._entry_row(self.scroll, e, f"{s.label} · {s.entropy:.0f} bits", C["danger"], "⚡ 一键强化")

    def _render_reused(self, r: HealthReport) -> None:
        """Render the reused-password groups section."""
        label(self.scroll, f"🔁  重复密码 ({len(r.reused)} 组 · {r.reused_count} 条)  ·  建议每个账号独立密码",
              13, "warning", weight="bold").pack(anchor="w", padx=4, pady=(4, 6))
        for idx, group in enumerate(r.reused, start=1):
            label(self.scroll, f"第 {idx} 组（{len(group)} 个账号共用同一密码）", 11, "text3").pack(
                anchor="w", padx=8, pady=(6, 2))
            for e in group:
                self._entry_row(self.scroll, e, e.host or e.category, C["text3"], "⚡ 生成独立密码", pad_x=6)

    def _render_old(self, r: HealthReport) -> None:
        """Render the outdated-password section."""
        label(self.scroll, f"🕒  超龄密码 ({len(r.old)})  ·  超过 {OLD_PASSWORD_DAYS} 天未更新",
              13, "primary", weight="bold").pack(anchor="w", padx=4, pady=(4, 6))
        now = time.time()
        for e in r.old:
            days = int((now - e.password_changed_at) / SECONDS_PER_DAY)
            self._entry_row(self.scroll, e, f"已 {days} 天未更新", C["warning"], "⚡ 更换强密码")

    def _entry_row(self, parent, e: Entry, badge_text: str, badge_color, fix_label: str, pad_x: int = 2) -> None:
        """Render one risk row: title, username, badge and edit/fix actions."""
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", padx=pad_x, pady=2)
        info = ctk.CTkFrame(row, fg_color="transparent")
        info.pack(side="left", fill="x", expand=True, padx=6, pady=6)
        label(info, e.display_title, 13, weight="bold", anchor="w").pack(anchor="w")
        label(info, e.username or "（无用户名）", 11, "text2", anchor="w").pack(anchor="w")

        label(row, badge_text, 11, badge_color, weight="bold").pack(side="left", padx=(0, 12))
        button(row, "✏️ 修改", lambda item=e: EntryDialog(self.app, entry_obj=item), "secondary",
               width=72, height=30, size=11).pack(side="right", padx=(6, 4))
        button(row, fix_label, lambda item=e: self._quick_fix(item), "primary",
               width=114, height=30, size=11).pack(side="right")
        divider(parent, pady=(1, 1))

    def _quick_fix(self, e: Entry) -> None:
        if not ask_yes_no(
            self.app,
            "确认强化密码",
            f"将为「{e.display_title}」生成新的 20 位强密码并更新到密码库（旧密码将保留在历史记录中），同时自动复制到剪贴板以便您前往对应网站修改。\n\n继续？",
        ):
            return
        new_pw = generate_password(PasswordOptions(length=QUICK_FIX_LENGTH))
        self.app.vault.update(e.id, password=new_pw)
        self.app.clipboard_guard.copy(new_pw, f"「{e.display_title}」的新强密码")
        self.app.vault_changed()
