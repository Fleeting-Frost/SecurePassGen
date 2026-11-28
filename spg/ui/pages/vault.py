"""Password vault management page: lightweight master-detail over wallpaper canvas."""

from __future__ import annotations

import time
import tkinter as tk
import webbrowser
from collections.abc import Callable
from tkinter import filedialog, ttk

import customtkinter as ctk

from ...core.crypto import CorruptVault, InvalidPassword
from ...core.vault import OLD_PASSWORD_DAYS, Entry, normalize_url
from ..dialogs import AskPasswordDialog, EntryDialog, HistoryDialog, ask_yes_no, show_error
from ..theme import C, f, menu_colors, mono
from ..widgets import BTN_STYLES, Card, StrengthMeter, button, divider, entry, label, option_menu
from . import Page

SORT_OPTIONS = {
    "最近更新": ("updated", True),
    "收藏优先": ("favorite", True),
    "标题 A-Z": ("title", False),
    "账号 A-Z": ("username", False),
    "网站 A-Z": ("site", False),
    "分类": ("category", False),
}
COLUMN_SORTS = {
    "fav": ("favorite", True, "★"),
    "title": ("title", False, "标题"),
    "username": ("username", False, "用户名"),
    "category": ("category", False, "分类"),
    "updated": ("updated", True, "更新时间"),
}
REVEAL_SECONDS = 30
SEARCH_DEBOUNCE_MS = 90
DETAIL_PULSE_MS = 220
SECONDS_PER_DAY = 86400
PASSWORD_MASK_MIN = 8
PASSWORD_MASK_MAX = 20
MENU_OFFSET_Y = 4
TOAST_LONG_MS = 3600
DEFAULT_SORT_COL = "updated"
DEFAULT_SORT_DESC = True
ALL_CATEGORIES = "全部分类"
DEFAULT_SORT_LABEL = "最近更新"
EMPTY_VAULT_TITLE = "密码库还是空的"
EMPTY_VAULT_SUB = "添加第一条密码，或从 Chrome CSV / 加密备份导入"
EMPTY_MATCH_TITLE = "没有匹配的密码记录"
EMPTY_MATCH_SUB = "试试更换搜索关键词或清除筛选条件"
TREE_COLUMNS = ("fav", "title", "username", "category", "updated")
TREE_COLUMN_WIDTHS = {
    "fav": (40, 36, "center", False),
    "title": (180, 110, "w", True),
    "username": (160, 100, "w", True),
    "category": (78, 64, "center", False),
    "updated": (108, 92, "center", False),
}
MENU_SEPARATOR: tuple[str | None, Callable | None] = (None, None)


class VaultPage(Page):
    """Master-detail vault browser: filterable entry list plus lightweight inspector."""

    def __init__(self, master, app):
        super().__init__(master, app)
        self._rev = -1
        self._search_job = None
        self._reveal_job = None
        self._revealed = False
        self._selected_id: str | None = None
        self._fav_only = False
        self._sort_col = DEFAULT_SORT_COL
        self._sort_desc = DEFAULT_SORT_DESC
        self._entries_by_id: dict[str, Entry] = {}

        # ── Header ──
        hdr = self.setup_header("密码库", "AES-256-GCM 全库密文存储 · Ctrl+F 搜索 · Ctrl+N 新增",
                                with_actions=True)
        button(hdr, "➕ 新增密码", self._add_entry, width=108, height=32).pack(side="left")
        self.import_btn = button(hdr, "📥 导入 ▾", self._open_import_menu, "secondary", width=90, height=32)
        self.import_btn.pack(side="left", padx=(6, 0))
        self.export_btn = button(hdr, "📤 导出 ▾", self._open_export_menu, "secondary", width=90, height=32)
        self.export_btn.pack(side="left", padx=(6, 0))

        self.grid_columnconfigure(0, weight=3)
        self.grid_columnconfigure(1, weight=2, minsize=340)
        self.grid_rowconfigure(2, weight=1)

        self._build_filter_bar()
        self._build_list_card()
        self._build_detail_card()

        self._update_heading_arrows()
        self.bind("<Destroy>", self._on_vault_destroy, add="+")

    # ── layout builders ──────────────────────────────────────────
    def _build_filter_bar(self) -> None:
        """Build the slim search / category / favorite / sort filter bar."""
        bar_card = Card(self, pad=10)
        bar_card.grid(row=1, column=0, columnspan=2, sticky="ew", padx=24, pady=(0, 12))
        bar = ctk.CTkFrame(bar_card.body, fg_color="transparent")
        bar.pack(fill="x")

        self.search_var = ctk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._schedule_refresh())
        self.search_entry = entry(bar, "搜索标题、用户名、网址、分类或备注…", textvariable=self.search_var, height=34)
        self.search_entry.pack(side="left", fill="x", expand=True)
        button(bar, "✕", self._clear_search, "ghost", width=32, height=34).pack(side="left", padx=(4, 8))

        self.cat_var = ctk.StringVar(value=ALL_CATEGORIES)
        self.cat_menu = option_menu(bar, [ALL_CATEGORIES], command=lambda _: self._refresh_list(),
                                    variable=self.cat_var, width=120)
        self.cat_menu.pack(side="left", padx=(0, 8))

        self.fav_btn = button(bar, "⭐ 仅看收藏", self._toggle_fav_filter, "secondary", width=104, height=34)
        self.fav_btn.pack(side="left", padx=(0, 8))

        self.sort_var = ctk.StringVar(value=DEFAULT_SORT_LABEL)
        self.sort_menu = option_menu(bar, list(SORT_OPTIONS), command=self._on_sort_menu,
                                     variable=self.sort_var, width=116)
        self.sort_menu.pack(side="left")

    def _build_list_card(self) -> None:
        """Build the left entry list (treeview) and its empty-state placeholder."""
        list_card = Card(self, pad=10)
        list_card.grid(row=2, column=0, sticky="nsew", padx=(24, 12), pady=(0, 22))
        self.list_wrap = ctk.CTkFrame(list_card.body, fg_color="transparent")
        self.list_wrap.pack(fill="both", expand=True)

        self.tree = ttk.Treeview(self.list_wrap, columns=TREE_COLUMNS, show="headings", style="Vault.Treeview",
                                 selectmode="extended")
        for col, (width, minwidth, anchor, stretch) in TREE_COLUMN_WIDTHS.items():
            self.tree.column(col, width=width, minwidth=minwidth, anchor=anchor, stretch=stretch)
        for col, (_, _, title_txt) in COLUMN_SORTS.items():
            self.tree.heading(col, text=title_txt, command=lambda c=col: self._on_heading_click(c))

        self.vsb = ctk.CTkScrollbar(self.list_wrap, orientation="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=self.vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        self.vsb.pack(side="right", fill="y")

        self.tree.bind("<<TreeviewSelect>>", lambda e: self._on_select())
        self.tree.bind("<Double-1>", self._on_double_click)
        self.tree.bind("<Button-3>", self._on_right_click)
        self.tree.bind("<Delete>", lambda e: self._delete_selected())

        self._build_empty_box(list_card.body)

    def _build_empty_box(self, parent) -> None:
        """Build the placeholder shown when the list has no rows to display."""
        self.empty_box = ctk.CTkFrame(parent, fg_color="transparent")
        self.empty_title = label(self.empty_box, EMPTY_VAULT_TITLE, 15, weight="bold")
        self.empty_title.pack(pady=(60, 6))
        self.empty_sub = label(self.empty_box, EMPTY_VAULT_SUB, 12, "text2")
        self.empty_sub.pack(pady=(0, 16))
        erow = ctk.CTkFrame(self.empty_box, fg_color="transparent")
        erow.pack()
        button(erow, "➕ 新增密码", self._add_entry, width=116).pack(side="left", padx=4)
        button(erow, "📥 导入 CSV", self._import_csv, "secondary", width=112).pack(side="left", padx=4)

    def _build_detail_card(self) -> None:
        """Build the right-hand detail card and its inspector contents."""
        self.detail_card = Card(self, pad=18)
        self.detail_card.grid(row=2, column=1, sticky="nsew", padx=(0, 24), pady=(0, 22))
        self._build_inspector(self.detail_card.body)

    def _build_inspector(self, parent) -> None:
        """Build the inspector: empty placeholder, summary, credential rows, metadata."""
        self.insp_empty = ctk.CTkFrame(parent, fg_color="transparent")
        self.insp_empty_lbl = label(self.insp_empty, "选择一条记录查看详情", 13, "text3", justify="center")
        self.insp_empty_lbl.pack(expand=True, pady=100)
        self.insp_batch_btn = button(self.insp_empty, "🗑 删除所选记录", self._delete_selected, "danger", width=150)

        self.insp_body = ctk.CTkScrollableFrame(parent, fg_color="transparent")

        self._build_inspector_summary(self.insp_body)
        self._build_inspector_credentials(self.insp_body)
        self._build_inspector_details(self.insp_body)

        self._show_empty_inspector()

    def _build_inspector_summary(self, parent) -> None:
        """Build the inspector title row, category chip and action buttons."""
        top = ctk.CTkFrame(parent, fg_color="transparent")
        top.pack(fill="x")
        self.d_title = label(top, "", 18, weight="bold", anchor="w", justify="left", wraplength=250)
        self.d_title.pack(side="left", fill="x", expand=True)
        self.d_fav_btn = button(top, "☆", self._toggle_current_fav, "ghost", width=34, height=34, size=16)
        self.d_fav_btn.pack(side="right")

        self.d_cat = ctk.CTkLabel(parent, text="默认", font=f(11, "bold"), fg_color=C["nav_active"],
                                  text_color=C["primary"], corner_radius=6, padx=10, pady=2)
        self.d_cat.pack(anchor="w", pady=(6, 12))

        acts = ctk.CTkFrame(parent, fg_color="transparent")
        acts.pack(fill="x", pady=(0, 6))
        button(acts, "✏️ 编辑", self._edit_current, "secondary", height=30, size=12).pack(side="left")
        self.d_hist_btn = button(acts, "🕘 历史", self._show_history, "secondary", height=30, size=12)
        self.d_hist_btn.pack(side="left", padx=8)
        button(acts, "🗑 删除", self._delete_selected, "danger", height=30, size=12).pack(side="right")

        divider(parent, pady=(10, 10))

    def _build_inspector_credentials(self, parent) -> None:
        """Build the username and password rows with their copy / reveal controls."""
        # Username (lightweight borderless row)
        label(parent, "用户名 / 邮箱", 11, "text3").pack(anchor="w")
        urow = ctk.CTkFrame(parent, fg_color="transparent")
        urow.pack(fill="x", pady=(2, 4))
        self.d_user = label(urow, "—", 13, anchor="w", wraplength=200, justify="left")
        self.d_user.pack(side="left", fill="x", expand=True)
        button(urow, "复制", self._copy_current_user, "ghost", width=52, height=26, size=11).pack(side="right")

        divider(parent, pady=(8, 10))

        # Password
        label(parent, "密码", 11, "text3").pack(anchor="w")
        prow = ctk.CTkFrame(parent, fg_color="transparent")
        prow.pack(fill="x", pady=(4, 6))
        self.d_pw_var = ctk.StringVar()
        self.d_pw_lbl = ctk.CTkLabel(prow, textvariable=self.d_pw_var, font=mono(13), text_color=C["text"],
                                     anchor="w", wraplength=180, justify="left")
        self.d_pw_lbl.pack(side="left", fill="x", expand=True)
        button(prow, "复制", self._copy_current_pw, "primary", width=54, height=28, size=11).pack(
            side="right", padx=(4, 0))
        self.d_eye_btn = button(prow, "👁", self._toggle_reveal, "ghost", width=32, height=28, size=13)
        self.d_eye_btn.pack(side="right")

        self.d_meter = StrengthMeter(parent, compact=True)
        self.d_meter.pack(fill="x", pady=(4, 6))

    def _build_inspector_details(self, parent) -> None:
        """Build the URL, notes and metadata sections (shown/hidden per entry)."""
        # URL
        self.url_section = ctk.CTkFrame(parent, fg_color="transparent")
        divider(self.url_section, pady=(8, 10))
        label(self.url_section, "网址", 11, "text3").pack(anchor="w")
        wrow = ctk.CTkFrame(self.url_section, fg_color="transparent")
        wrow.pack(fill="x", pady=(2, 4))
        self.d_url = label(wrow, "", 12, "primary", anchor="w", wraplength=165, justify="left")
        self.d_url.pack(side="left", fill="x", expand=True)
        button(wrow, "复制", self._copy_current_url, "ghost", width=48, height=26, size=11).pack(
            side="right", padx=(4, 0))
        button(wrow, "打开", self._open_current_url, "secondary", width=52, height=26, size=11).pack(side="right")

        # Notes
        self.notes_section = ctk.CTkFrame(parent, fg_color="transparent")
        divider(self.notes_section, pady=(8, 10))
        label(self.notes_section, "备注", 11, "text3").pack(anchor="w")
        self.d_notes = ctk.CTkTextbox(self.notes_section, height=76, corner_radius=8, border_width=1,
                                      border_color=C["border"], fg_color=C["input"], text_color=C["text"],
                                      font=f(12))
        self.d_notes.pack(fill="x", pady=(6, 4))
        self.d_notes.configure(state="disabled")

        # Metadata
        self.meta_divider = divider(parent, pady=(10, 10))
        self.d_meta = label(parent, "", 11, "text3", anchor="w", justify="left")
        self.d_meta.pack(fill="x")
        self.d_age = label(parent, "", 11, "warning", anchor="w")
        self.d_age.pack(fill="x", pady=(2, 0))

    def _on_vault_destroy(self, ev=None):
        """Cancel pending search/reveal jobs when the page is destroyed."""
        if ev is not None and ev.widget is not self:
            return
        if self._search_job:
            try:
                self.after_cancel(self._search_job)
            except Exception:
                pass
            self._search_job = None
        self._cancel_reveal()

    # ── lifecycle & sync ──────────────────────────────────────────
    def on_show(self) -> None:
        """Refresh the list when the vault revision changed since the last visit."""
        if self._rev != self.app.vault.revision:
            self.on_vault_changed()

    def on_vault_changed(self) -> None:
        """Reload categories and the entry list after any vault mutation."""
        if not self.app.vault.is_unlocked:
            return
        self._rev = self.app.vault.revision
        cats = [ALL_CATEGORIES] + self.app.vault.categories()
        self.cat_menu.configure(values=cats)
        if self.cat_var.get() not in cats:
            self.cat_var.set(ALL_CATEGORIES)
        self._refresh_list()

    def focus_default(self) -> None:
        """Focus the search box when the page becomes visible."""
        self.search_entry.focus_set()

    def on_shortcut(self, action: str) -> None:
        """Handle global keyboard shortcuts routed by the shell."""
        if action == "find":
            self.search_entry.focus_set()
            self.search_entry.select_range(0, "end")
        elif action == "new":
            self._add_entry()

    def _schedule_refresh(self) -> None:
        """Debounce search-box edits before the list is requeried."""
        if self._search_job:
            self.after_cancel(self._search_job)
        self._search_job = self.after(SEARCH_DEBOUNCE_MS, self._refresh_list)

    def _clear_search(self) -> None:
        """Reset the search box and keep keyboard focus in it."""
        self.search_var.set("")
        self.search_entry.focus_set()

    def _toggle_fav_filter(self) -> None:
        """Toggle the favorites-only filter."""
        self._fav_only = not self._fav_only
        style = "primary" if self._fav_only else "secondary"
        self.fav_btn.configure(**BTN_STYLES[style])
        self._refresh_list()

    def _on_sort_menu(self, choice: str) -> None:
        """Apply the sort preset chosen from the sort menu."""
        col, desc = SORT_OPTIONS.get(choice, (DEFAULT_SORT_COL, DEFAULT_SORT_DESC))
        self._sort_col, self._sort_desc = col, desc
        self._update_heading_arrows()
        self._refresh_list()

    def _on_heading_click(self, col: str) -> None:
        """Sort by a clicked column, flipping direction when it is already active."""
        if self._sort_col == col:
            self._sort_desc = not self._sort_desc
        else:
            self._sort_col = col
            self._sort_desc = COLUMN_SORTS[col][1]
        self._update_heading_arrows()
        self._refresh_list()

    def _update_heading_arrows(self) -> None:
        """Show a sort-direction arrow on the active column heading."""
        for col, (_, _, base) in COLUMN_SORTS.items():
            arrow = (" ▼" if self._sort_desc else " ▲") if col == self._sort_col else ""
            self.tree.heading(col, text=base + arrow)

    def _refresh_list(self) -> None:
        """Re-query the vault, rebuild the list and restore the selection."""
        self._search_job = None
        if not self.app.vault.is_unlocked:
            return
        items = self._query_items()
        prev_sel = self.tree.selection()
        target_id = self._selected_id or (prev_sel[0] if prev_sel else None)

        self._fill_tree(items)
        self._apply_empty_state(len(self.app.vault.entries), items)
        self._restore_selection(items, target_id)

    def _query_items(self) -> list[Entry]:
        """Run the current search / filter / sort query against the unlocked vault."""
        cat = None if self.cat_var.get() == ALL_CATEGORIES else self.cat_var.get()
        return self.app.vault.query(
            text=self.search_var.get(),
            category=cat,
            favorites_only=self._fav_only,
            sort=self._sort_col,
            descending=self._sort_desc,
        )

    def _fill_tree(self, items: list[Entry]) -> None:
        """Replace the tree rows with `items` and rebuild the id → entry index."""
        self.tree.delete(*self.tree.get_children())
        self._entries_by_id = {e.id: e for e in items}
        for e in items:
            ts = time.strftime("%Y-%m-%d", time.localtime(e.updated_at))
            self.tree.insert("", "end", iid=e.id, values=(
                "★" if e.favorite else "",
                e.display_title,
                e.username or "—",
                e.category,
                ts,
            ))

    def _apply_empty_state(self, total: int, items: list[Entry]) -> None:
        """Swap between the tree and the empty placeholder for the current result set."""
        if total == 0:
            title, sub = EMPTY_VAULT_TITLE, EMPTY_VAULT_SUB
        elif not items:
            title, sub = EMPTY_MATCH_TITLE, EMPTY_MATCH_SUB
        else:
            self.empty_box.pack_forget()
            self.list_wrap.pack(fill="both", expand=True)
            return
        self.list_wrap.pack_forget()
        self.empty_title.configure(text=title)
        self.empty_sub.configure(text=sub)
        self.empty_box.pack(fill="both", expand=True)

    def _restore_selection(self, items: list[Entry], target_id: str | None) -> None:
        """Re-select `target_id` (or the first row) and render its inspector."""
        if target_id and target_id in self._entries_by_id:
            selected = self._entries_by_id[target_id]
        elif items:
            selected, target_id = items[0], items[0].id
        else:
            self._selected_id = None
            self._show_empty_inspector()
            return
        self.tree.selection_set(target_id)
        self.tree.focus(target_id)
        self._render_inspector(selected)

    # ── Inspector rendering ───────────────────────────────────────
    def _cancel_reveal(self) -> None:
        """Stop the auto-hide timer and return the password to masked state."""
        if self._reveal_job:
            self.after_cancel(self._reveal_job)
            self._reveal_job = None
        self._revealed = False

    def _show_empty_inspector(self, batch_count: int = 0) -> None:
        """Show the inspector placeholder, with a batch-delete hint when multi-selecting."""
        self._cancel_reveal()
        self.insp_body.pack_forget()
        self.insp_empty.pack(fill="both", expand=True)
        if batch_count > 1:
            self.insp_empty_lbl.configure(text=f"已选中 {batch_count} 条密码记录")
            self.insp_batch_btn.pack(pady=(0, 40))
        else:
            self.insp_empty_lbl.configure(text="选择一条记录查看详情\n或点击右上角「新增密码」")
            self.insp_batch_btn.pack_forget()

    def _render_inspector(self, e: Entry) -> None:
        """Render entry `e` into the inspector."""
        prev_id = self._selected_id
        self._cancel_reveal()
        self._selected_id = e.id
        self.insp_empty.pack_forget()
        self.insp_body.pack(fill="both", expand=True)
        if prev_id != e.id and self.winfo_y() == 0:
            self.detail_card.pulse_border(C["primary"], duration_ms=DETAIL_PULSE_MS)

        self._render_inspector_summary(e)
        self._render_inspector_sections(e)
        self._render_inspector_meta(e)

    def _render_inspector_summary(self, e: Entry) -> None:
        """Fill the title / favorite / category / username / password widgets."""
        self.d_title.configure(text=e.display_title)
        self.d_fav_btn.configure(text="★" if e.favorite else "☆",
                                 text_color=C["warning"] if e.favorite else C["text2"])
        self.d_cat.configure(text=e.category or "默认")
        self.d_hist_btn.configure(text=f"🕘 历史 ({len(e.history)})")
        self.d_user.configure(text=e.username or "（未填写）", text_color=C["text"] if e.username else C["text3"])

        self.d_eye_btn.configure(text="👁")
        self._set_pw_masked(e.password)
        self.d_meter.set(e.password)

    def _render_inspector_sections(self, e: Entry) -> None:
        """Show or hide the URL and notes sections for entry `e`."""
        if e.url.strip():
            self.d_url.configure(text=e.url.strip())
            self.url_section.pack(
                fill="x",
                before=self.notes_section if self.notes_section.winfo_ismapped() else self.meta_divider,
            )
        else:
            self.url_section.pack_forget()

        if e.notes.strip():
            self.d_notes.configure(state="normal")
            self.d_notes.delete("1.0", "end")
            self.d_notes.insert("1.0", e.notes)
            self.d_notes.configure(state="disabled")
            self.notes_section.pack(fill="x", before=self.meta_divider)
        else:
            self.notes_section.pack_forget()

    def _render_inspector_meta(self, e: Entry) -> None:
        """Fill the created/updated metadata and the stale-password warning."""
        created = time.strftime("%Y-%m-%d %H:%M", time.localtime(e.created_at))
        updated = time.strftime("%Y-%m-%d %H:%M", time.localtime(e.updated_at))
        self.d_meta.configure(text=f"创建于：{created}\n更新于：{updated}")
        days = int((time.time() - e.password_changed_at) / SECONDS_PER_DAY)
        if days >= OLD_PASSWORD_DAYS:
            self.d_age.configure(text=f"⚠ 密码已 {days} 天未更新，建议更换")
            self.d_age.pack(fill="x", pady=(4, 0))
        else:
            self.d_age.pack_forget()

    def _set_pw_masked(self, pw: str) -> None:
        """Display `pw` as a fixed-width bullet mask with the eye toggle reset."""
        self.d_pw_var.set("•" * min(max(len(pw), PASSWORD_MASK_MIN), PASSWORD_MASK_MAX))
        self.d_eye_btn.configure(text="👁")

    def _current(self) -> Entry | None:
        """Return the entry currently shown in the inspector, if any."""
        return self.app.vault.get(self._selected_id) if self._selected_id else None

    def _on_select(self) -> None:
        """Render the single selected row, or the multi-select placeholder."""
        sel = self.tree.selection()
        if len(sel) == 1:
            e = self._entries_by_id.get(sel[0])
            if e:
                self._render_inspector(e)
                return
        self._selected_id = None
        self._show_empty_inspector(batch_count=len(sel))

    def _on_double_click(self, ev) -> None:
        """Copy the password of the double-clicked cell."""
        if self.tree.identify_region(ev.x, ev.y) != "cell":
            return
        row_id = self.tree.identify_row(ev.y)
        e = self._entries_by_id.get(row_id)
        if e:
            self.app.clipboard_guard.copy(e.password, f"「{e.display_title}」的密码")

    def _on_right_click(self, ev) -> None:
        """Open the context menu for the row under the pointer."""
        row_id = self.tree.identify_row(ev.y)
        if not row_id:
            return
        sel = list(self.tree.selection())
        if row_id not in sel:
            self.tree.selection_set(row_id)
            sel = [row_id]
        if len(sel) == 1:
            e = self._entries_by_id.get(sel[0])
            if not e:
                return
            items = self._entry_menu_items(e)
        else:
            items = [(f"🗑 删除选中的 {len(sel)} 条记录", self._delete_selected)]
        self._show_menu(items, ev.x_root, ev.y_root)

    def _entry_menu_items(self, e: Entry) -> list[tuple[str | None, Callable | None]]:
        """Build the single-entry context menu commands."""
        items: list[tuple[str | None, Callable | None]] = [
            ("📋 复制密码",
             lambda: self.app.clipboard_guard.copy(e.password, f"「{e.display_title}」的密码")),
        ]
        if e.username:
            items.append(("👤 复制用户名",
                          lambda: self.app.clipboard_guard.copy(e.username, "用户名", sensitive=False)))
        if e.url.strip():
            items.append(("🌐 在浏览器打开", lambda: webbrowser.open(normalize_url(e.url))))
        items.append(MENU_SEPARATOR)
        items.append(("☆ 取消收藏" if e.favorite else "⭐ 添加收藏",
                      lambda: self._toggle_fav_by_id(e.id)))
        items.append(("✏️ 编辑", lambda: EntryDialog(self.app, entry_obj=e)))
        items.append((f"🕘 历史密码 ({len(e.history)})", lambda: HistoryDialog(self.app, e)))
        items.append(MENU_SEPARATOR)
        items.append(("🗑 删除", self._delete_selected))
        return items

    # ── Entry actions ─────────────────────────────────────────────
    def _add_entry(self) -> None:
        """Open a blank entry dialog."""
        EntryDialog(self.app)

    def _edit_current(self) -> None:
        """Open the entry dialog for the inspected entry."""
        e = self._current()
        if e:
            EntryDialog(self.app, entry_obj=e)

    def _show_history(self) -> None:
        """Open the password-history dialog for the inspected entry."""
        e = self._current()
        if e:
            HistoryDialog(self.app, e)

    def _toggle_fav_by_id(self, entry_id: str) -> None:
        """Flip the favorite flag of one entry and refresh the page."""
        e = self.app.vault.get(entry_id)
        if not e:
            return
        self.app.vault.update(entry_id, favorite=not e.favorite)
        self.app.vault_changed()

    def _toggle_current_fav(self) -> None:
        """Flip the favorite flag of the inspected entry."""
        if self._selected_id:
            self._toggle_fav_by_id(self._selected_id)

    def _copy_current_user(self) -> None:
        """Copy the inspected username through the clipboard guard."""
        e = self._current()
        if e and e.username:
            self.app.clipboard_guard.copy(e.username, "用户名", sensitive=False)

    def _copy_current_pw(self) -> None:
        """Copy the inspected password through the clipboard guard."""
        e = self._current()
        if e:
            self.app.clipboard_guard.copy(e.password, f"「{e.display_title}」的密码")

    def _copy_current_url(self) -> None:
        """Copy the inspected URL through the clipboard guard."""
        e = self._current()
        if e and e.url.strip():
            self.app.clipboard_guard.copy(e.url.strip(), "网址", sensitive=False)

    def _open_current_url(self) -> None:
        """Open the inspected URL in the system browser."""
        e = self._current()
        if e and e.url.strip():
            webbrowser.open(normalize_url(e.url))

    def _toggle_reveal(self) -> None:
        """Reveal the inspected password for a limited time, or mask it again."""
        e = self._current()
        if not e:
            return
        if self._revealed:
            self._cancel_reveal()
            self._set_pw_masked(e.password)
        else:
            self._revealed = True
            self.d_pw_var.set(e.password)
            self.d_eye_btn.configure(text="🙈")
            self._reveal_job = self.after(REVEAL_SECONDS * 1000, self._auto_hide_pw)

    def _auto_hide_pw(self) -> None:
        """Mask the password again once the reveal window elapsed."""
        self._reveal_job = None
        self._revealed = False
        e = self._current()
        if e:
            self._set_pw_masked(e.password)

    def _delete_selected(self) -> None:
        """Delete the selected rows after a danger confirmation."""
        sel = list(self.tree.selection())
        if not sel:
            return
        if not ask_yes_no(self.app, "确认删除", self._delete_confirm_message(sel), kind="danger"):
            return
        removed = self.app.vault.delete(sel)
        if self._selected_id in sel:
            self._selected_id = None
        self.app.vault_changed()
        self.app.toast.show(f"已删除 {removed} 条记录", "info")

    def _delete_confirm_message(self, sel: list[str]) -> str:
        """Build the confirmation text for single or batch deletion."""
        if len(sel) == 1:
            e = self._entries_by_id.get(sel[0])
            title = e.display_title if e else ""
            return f"确定永久删除「{title}」？\n此操作不可恢复。"
        return f"确定永久删除选中的 {len(sel)} 条密码记录？\n此操作不可恢复。"

    # ── Import / Export ───────────────────────────────────────────
    def _popup_menu(self, anchor_btn, items) -> None:
        """Show `items` as a dropdown menu anchored below `anchor_btn`."""
        x = anchor_btn.winfo_rootx()
        y = anchor_btn.winfo_rooty() + anchor_btn.winfo_height() + MENU_OFFSET_Y
        self._show_menu(items, x, y)

    def _show_menu(self, items, x: int, y: int) -> None:
        """Popup a context menu built from `(label, command)` pairs at `(x, y)`."""
        menu = tk.Menu(self, **menu_colors())
        for text, cmd in items:
            if cmd is None:
                menu.add_separator()
            else:
                menu.add_command(label=text, command=cmd)
        try:
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()

    def _open_import_menu(self) -> None:
        """Open the import dropdown."""
        self._popup_menu(self.import_btn, [
            ("📄 Chrome / 通用 CSV...", self._import_csv),
            ("🧾 JSON 文件...", self._import_json),
            ("🔐 加密备份 (.spv)...", self._import_backup),
        ])

    def _open_export_menu(self) -> None:
        """Open the export dropdown."""
        self._popup_menu(self.export_btn, [
            ("🔐 加密备份 (.spv) [推荐]...", self._export_backup),
            ("📄 Chrome CSV (明文)...", lambda: self._export_plain("csv")),
            ("🧾 JSON 文件 (明文)...", lambda: self._export_plain("json")),
        ])

    def _ask_open_path(self, title: str, spec: tuple[str, str]) -> str:
        """Ask for a file to import; returns an empty string when cancelled."""
        return filedialog.askopenfilename(parent=self.app, title=title,
                                          filetypes=[spec, ("所有文件", "*.*")])

    def _ask_save_path(self, title: str, defaultextension: str, initialfile: str, filetypes) -> str:
        """Ask for a file to export; returns an empty string when cancelled."""
        return filedialog.asksaveasfilename(parent=self.app, title=title, defaultextension=defaultextension,
                                            initialfile=initialfile, filetypes=filetypes)

    def _run_import(self, importer: Callable[[], tuple[int, int]]) -> None:
        """Run a synchronous importer and report added/skipped counts."""
        try:
            added, skipped = importer()
        except Exception as exc:
            show_error(self.app, "导入失败", str(exc))
            return
        self.app.vault_changed()
        self.app.toast.show(f"导入完成：新增 {added} 条，跳过重复/无效 {skipped} 条", "success", TOAST_LONG_MS)

    def _import_csv(self) -> None:
        """Import entries from a Chrome / generic CSV file."""
        path = self._ask_open_path("导入 Chrome / 通用 CSV", ("CSV 文件", "*.csv"))
        if not path:
            return
        self._run_import(lambda: self.app.vault.import_csv(path))

    def _import_json(self) -> None:
        """Import entries from a JSON file."""
        path = self._ask_open_path("导入 JSON 文件", ("JSON 文件", "*.json"))
        if not path:
            return
        self._run_import(lambda: self.app.vault.import_json(path))

    def _import_backup(self) -> None:
        """Import an encrypted .spv backup in the background."""
        path = self._ask_open_path("导入加密备份 (.spv)", ("SecurePassGen 备份", "*.spv"))
        if not path:
            return
        pw = AskPasswordDialog.ask(self.app, "解密备份文件", "请输入该备份文件的主密码：", ok_text="导入")
        if not pw:
            return

        def done(res):
            added, skipped = res
            self.app.vault_changed()
            self.app.toast.show(f"备份导入完成：新增 {added} 条，跳过重复 {skipped} 条", "success", TOAST_LONG_MS)

        def fail(exc):
            msg = "备份主密码错误" if isinstance(exc, InvalidPassword) else (
                f"备份文件损坏：{exc}" if isinstance(exc, CorruptVault) else str(exc))
            show_error(self.app, "导入失败", msg)

        self.app.run_bg(lambda: self.app.vault.import_backup(path, pw), done, fail)

    def _export_backup(self) -> None:
        """Export the whole vault as an encrypted .spv backup."""
        path = self._ask_save_path(
            "导出加密备份", ".spv", time.strftime("SecurePassGen_%Y%m%d.spv"),
            [("SecurePassGen 加密备份", "*.spv")],
        )
        if not path:
            return
        try:
            self.app.vault.export_backup(path)
        except Exception as exc:
            show_error(self.app, "导出失败", str(exc))
            return
        self.app.toast.show("加密备份已导出", "success")

    def _export_plain(self, fmt: str) -> None:
        """Export plaintext CSV/JSON after re-verifying the master password."""
        label_fmt = "Chrome CSV" if fmt == "csv" else "JSON"
        pw = AskPasswordDialog.ask(
            self.app,
            f"导出明文 {label_fmt}",
            f"导出的 {label_fmt} 文件不包含加密保护，请妥善保管并及时删除。\n请输入当前主密码以确认导出：",
            ok_text="验证并导出",
            kind="danger",
        )
        if not pw:
            return

        def verified(ok: bool):
            if not ok:
                show_error(self.app, "验证失败", "主密码错误，已取消导出。")
                return
            path = self._ask_plain_save_path(fmt, label_fmt)
            if not path:
                return
            self._write_plain_export(fmt, label_fmt, path)

        self.app.run_bg(lambda: self.app.vault.verify_master(pw), verified)

    def _ask_plain_save_path(self, fmt: str, label_fmt: str) -> str:
        """Ask where to write the plaintext export for format `fmt`."""
        ext = ".csv" if fmt == "csv" else ".json"
        ftypes = [("CSV 文件", "*.csv")] if fmt == "csv" else [("JSON 文件", "*.json")]
        return self._ask_save_path(f"导出 {label_fmt}", ext, time.strftime(f"passwords_%Y%m%d{ext}"), ftypes)

    def _write_plain_export(self, fmt: str, label_fmt: str, path: str) -> None:
        """Write the plaintext export and report the exported row count."""
        try:
            count = self.app.vault.export_csv(path) if fmt == "csv" else self.app.vault.export_json(path)
        except Exception as exc:
            show_error(self.app, "导出失败", str(exc))
            return
        self.app.toast.show(f"已导出 {count} 条记录到 {label_fmt}", "success", TOAST_LONG_MS)
