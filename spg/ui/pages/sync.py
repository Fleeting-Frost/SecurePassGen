"""WebDAV ciphertext-only sync and encrypted backup management page."""

from __future__ import annotations

import time
from tkinter import filedialog

import customtkinter as ctk

from ...core.crypto import CorruptVault, InvalidPassword
from ...core.settings import Settings
from ...core.vault import Vault
from ...core.webdav import WebDavClient, WebDavConfig
from ...platform import win32
from ..dialogs import AskPasswordDialog, ask_yes_no, show_error
from ..theme import C
from ..widgets import Card, PasswordField, button, divider, entry, label, switch
from . import Page

DEFAULT_REMOTE_DIR = "SecurePassGen"
TIMESTAMP_FORMAT = "%Y-%m-%d %H:%M:%S"
BACKUP_FILENAME_FORMAT = "SecurePassGen_%Y%m%d.spv"
TOAST_ERROR_MS = 4000


class SyncPage(Page):
    """WebDAV ciphertext sync, cloud snapshots and local encrypted backups."""

    def __init__(self, master, app):
        super().__init__(master, app)
        s = app.settings

        hdr = self.setup_header("备份与同步", "WebDAV 密文云同步与加密快照 · 本地/云端全程 AES-256-GCM 密文",
                                with_actions=True)
        self.top_sync_btn = button(hdr, "🔄 智能双向同步", self.smart_sync, width=136, height=32)
        self.top_sync_btn.pack()

        self.grid_columnconfigure(0, weight=3)
        self.grid_columnconfigure(1, weight=2, minsize=310)
        self.grid_rowconfigure(1, weight=1)

        # ── Left: WebDAV configuration ──
        cfg = Card(self, "WebDAV 同步源", "支持坚果云、Nextcloud、AList、自建 NAS WebDAV", pad=16)
        cfg.grid(row=1, column=0, sticky="nsew", padx=(24, 12), pady=(0, 22))
        self._build_webdav_form(cfg, s)

        # ── Right: Cloud snapshots & local backups ──
        right_card = Card(self, "云端加密快照", "仅保存密文 .spv", pad=16)
        right_card.grid(row=1, column=1, sticky="nsew", padx=(0, 24), pady=(0, 22))
        self._build_snapshot_panel(right_card)

    # ── construction ─────────────────────────────────────────────
    def _build_webdav_form(self, card: Card, s: Settings) -> None:
        """Fill the WebDAV configuration card with credentials, actions and status line."""
        label(card.body, "服务器地址 (URL)", 12, "text2").pack(anchor="w")
        self.url_e = entry(card.body, "例如：https://dav.jianguoyun.com/dav/")
        self.url_e.pack(fill="x", pady=(4, 10))
        if s.webdav_url:
            self.url_e.insert(0, s.webdav_url)

        row = ctk.CTkFrame(card.body, fg_color="transparent")
        row.pack(fill="x")
        left = ctk.CTkFrame(row, fg_color="transparent")
        left.pack(side="left", fill="x", expand=True, padx=(0, 8))
        right = ctk.CTkFrame(row, fg_color="transparent")
        right.pack(side="left", fill="x", expand=True, padx=(8, 0))

        label(left, "账号 / 用户名", 12, "text2").pack(anchor="w")
        self.user_e = entry(left, "WebDAV 用户名或邮箱")
        self.user_e.pack(fill="x", pady=(4, 10))
        if s.webdav_username:
            self.user_e.insert(0, s.webdav_username)

        label(right, "密码 / 应用专用密码", 12, "text2").pack(anchor="w")
        self.pw_field = PasswordField(right, "Windows DPAPI 本地加密保存")
        self.pw_field.pack(fill="x", pady=(4, 10))
        saved_pw = win32.dpapi_unprotect(s.webdav_password_enc)
        if saved_pw:
            self.pw_field.set(saved_pw)

        row2 = ctk.CTkFrame(card.body, fg_color="transparent")
        row2.pack(fill="x", pady=(2, 10))
        dbox = ctk.CTkFrame(row2, fg_color="transparent")
        dbox.pack(side="left", fill="x", expand=True, padx=(0, 12))
        label(dbox, "远端存放目录", 12, "text2").pack(anchor="w")
        self.dir_e = entry(dbox, DEFAULT_REMOTE_DIR)
        self.dir_e.pack(fill="x", pady=(4, 0))
        self.dir_e.insert(0, s.webdav_remote_dir or DEFAULT_REMOTE_DIR)

        self.v_ssl = ctk.BooleanVar(value=s.webdav_verify_ssl)
        switch(row2, "校验 HTTPS SSL 证书", self.v_ssl).pack(side="right", anchor="s", pady=(0, 6))

        divider(card.body, pady=(8, 12))

        btns = ctk.CTkFrame(card.body, fg_color="transparent")
        btns.pack(fill="x")
        self.test_btn = button(btns, "🔗 测试连接", self.test_connection, "secondary", width=106)
        self.test_btn.pack(side="left")
        button(btns, "💾 保存配置", self.save_config, "secondary", width=100).pack(side="left", padx=8)
        self.push_btn = button(btns, "☁ 上传覆盖云端", self.push_vault, "secondary", width=124)
        self.push_btn.pack(side="left")
        self.snap_btn = button(btns, "📌 推送加密快照", self.push_snapshot, "primary", width=128)
        self.snap_btn.pack(side="right")

        self.status_lbl = label(card.body,
                                f"上次同步：{s.webdav_last_sync}" if s.webdav_last_sync else "尚未执行同步",
                                11, "text3", anchor="w", justify="left", wraplength=500)
        self.status_lbl.pack(fill="x", pady=(14, 0))

    def _build_snapshot_panel(self, card: Card) -> None:
        """Fill the cloud snapshot card with the remote list and local import/export actions."""
        self.refresh_btn = button(card.head, "刷新", self.refresh_snapshots, "ghost",
                                  width=52, height=26, size=11)
        self.refresh_btn.pack(side="right")

        self.snap_scroll = ctk.CTkScrollableFrame(card.body, fg_color="transparent")
        self.snap_scroll.pack(fill="both", expand=True)
        label(self.snap_scroll, "配置 WebDAV 后点击「刷新」查看远端加密快照。", 12, "text3",
              wraplength=250, justify="center").pack(pady=36)

        divider(card.body, pady=(10, 10))
        lrow = ctk.CTkFrame(card.body, fg_color="transparent")
        lrow.pack(fill="x")
        button(lrow, "💾 本地导出 .spv", self._export_local, "secondary", height=32, size=11).pack(
            side="left", fill="x", expand=True, padx=(0, 6))
        button(lrow, "📥 本地导入 .spv", self._import_local, "secondary", height=32, size=11).pack(
            side="left", fill="x", expand=True)

    # ── lifecycle ────────────────────────────────────────────────
    def on_show(self) -> None:
        self.app.notice_island.show_sync_notice()

    # ── config & status helpers ──────────────────────────────────
    def _config(self) -> WebDavConfig:
        """Build a WebDavConfig from the current form values."""
        return WebDavConfig(
            url=self.url_e.get().strip(),
            username=self.user_e.get().strip(),
            password=self.pw_field.get(),
            remote_dir=self.dir_e.get().strip() or DEFAULT_REMOTE_DIR,
            verify_ssl=self.v_ssl.get(),
        )

    def save_config(self, silent: bool = False) -> None:
        """Persist the WebDAV form into settings (password stored DPAPI-protected)."""
        s = self.app.settings
        s.webdav_url = self.url_e.get().strip()
        s.webdav_username = self.user_e.get().strip()
        try:
            s.webdav_password_enc = win32.dpapi_protect(self.pw_field.get())
        except Exception:
            s.webdav_password_enc = ""
        s.webdav_remote_dir = self.dir_e.get().strip() or DEFAULT_REMOTE_DIR
        s.webdav_verify_ssl = self.v_ssl.get()
        s.save()
        if not silent:
            self.app.toast.show("WebDAV 配置已安全保存", "success")

    def _build_client(self, report_on_error: bool = False) -> WebDavClient | None:
        """Save the config silently and return a client, or None after reporting the failure."""
        self.save_config(silent=True)
        try:
            return WebDavClient(self._config())
        except Exception as exc:
            self.app.toast.show(str(exc), "warning")
            if report_on_error:
                self.status_lbl.configure(text=str(exc), text_color=C["danger"])
            return None

    def _set_busy(self, busy: bool, msg: str = "") -> None:
        state = "disabled" if busy else "normal"
        for b in (self.top_sync_btn, self.test_btn, self.push_btn, self.snap_btn, self.refresh_btn):
            b.configure(state=state)
        if msg:
            self.status_lbl.configure(text=msg, text_color=C["primary"] if busy else C["text3"])

    def _mark_synced(self, summary: str) -> None:
        ts = time.strftime(TIMESTAMP_FORMAT)
        self.app.settings.webdav_last_sync = f"{ts} · {summary}"
        self.app.settings.save()
        self.status_lbl.configure(text=f"上次同步：{self.app.settings.webdav_last_sync}", text_color=C["success"])

    def _fail(self, exc: Exception) -> None:
        """Leave busy state and surface a background-task failure."""
        self._set_busy(False)
        self.status_lbl.configure(text=str(exc), text_color=C["danger"])
        self.app.toast.show(str(exc), "error", TOAST_ERROR_MS)

    # ── sync actions ─────────────────────────────────────────────
    def test_connection(self) -> None:
        client = self._build_client(report_on_error=True)
        if client is None:
            return
        self._set_busy(True, "正在连接 WebDAV 服务器…")

        def done(msg: str) -> None:
            self._set_busy(False)
            self.status_lbl.configure(text=msg, text_color=C["success"])
            self.app.toast.show("WebDAV 连接成功", "success")

        self.app.run_bg(client.test_connection, done, self._fail)

    def push_vault(self) -> None:
        client = self._build_client()
        if client is None:
            return
        if not ask_yes_no(
            self.app,
            "确认上传密文覆盖",
            "将把当前加密后的 vault.spv 密文上传覆盖云端主库（不会上传任何明文）。继续？",
        ):
            return
        self._set_busy(True, "正在上传 AES-256-GCM 密文…")
        raw = self.app.vault.export_encrypted_bytes()

        def done(_) -> None:
            self._set_busy(False)
            self._mark_synced(f"已上传 {len(self.app.vault.entries)} 条密文记录")
            self.app.toast.show("加密密码库已上传至 WebDAV", "success")

        self.app.run_bg(lambda: client.upload_vault(raw), done, self._fail)

    def smart_sync(self) -> None:
        client = self._build_client()
        if client is None:
            return
        self._set_busy(True, "正在获取云端密文状态…")
        self.app.run_bg(client.download_vault,
                        lambda remote: self._on_remote_fetched(client, remote),
                        self._fail)

    def _on_remote_fetched(self, client: WebDavClient, remote_bytes: bytes | None) -> None:
        """Continue the two-way sync once the remote ciphertext state is known."""
        if remote_bytes is None:
            self._upload_first_sync(client, self.app.vault.export_encrypted_bytes())
            return

        self._set_busy(False)
        pw = AskPasswordDialog.ask(
            self.app,
            "解密云端密码库",
            "检测到云端已有 vault.spv 密文文件，请输入该密码库的主密码以执行双向合并：",
            ok_text="解密并同步",
        )
        if not pw:
            self.status_lbl.configure(text="已取消同步", text_color=C["text3"])
            return

        self._set_busy(True, "正在解密并合并云端与本地密文…")
        self.app.run_bg(lambda: self._merge_remote(client, remote_bytes, pw),
                        self._merge_synced, self._merge_failed)

    def _upload_first_sync(self, client: WebDavClient, local_bytes: bytes) -> None:
        """Upload the local ciphertext when the cloud holds no vault yet."""
        self._set_busy(True, "云端尚无密码库，正在上传本地密文…")

        def done(_) -> None:
            self._set_busy(False)
            self._mark_synced(f"首次同步上传 {len(self.app.vault.entries)} 条")
            self.app.toast.show("已首次上传加密密码库到 WebDAV", "success")

        self.app.run_bg(lambda: client.upload_vault(local_bytes), done, self._fail)

    def _merge_remote(self, client: WebDavClient, remote_bytes: bytes, password: str) -> dict[str, int]:
        """Decrypt the remote ciphertext, merge both directions and re-upload the merged ciphertext."""
        entries, deleted = Vault.decrypt_bytes(remote_bytes, password)
        stats = self.app.vault.merge_remote(entries, deleted)
        client.upload_vault(self.app.vault.export_encrypted_bytes())
        return stats

    def _merge_synced(self, stats: dict[str, int]) -> None:
        self._set_busy(False)
        self.app.vault_changed()
        summary = f"新增 {stats['added']} · 更新 {stats['updated']} · 同步删除 {stats['deleted']}"
        self._mark_synced(summary)
        self.app.toast.show(f"双向同步完成（{summary}）", "success", TOAST_ERROR_MS)

    def _merge_failed(self, exc: Exception) -> None:
        self._set_busy(False)
        msg = "云端密文主密码错误" if isinstance(exc, InvalidPassword) else (
            f"云端密文文件损坏：{exc}" if isinstance(exc, CorruptVault) else str(exc))
        self.status_lbl.configure(text=msg, text_color=C["danger"])
        show_error(self.app, "同步失败", msg)

    def push_snapshot(self) -> None:
        client = self._build_client()
        if client is None:
            return
        self._set_busy(True, "正在推送时间戳加密快照…")
        raw = self.app.vault.export_encrypted_bytes()

        def done(name: str) -> None:
            self._set_busy(False)
            self._mark_synced(f"已创建快照 {name}")
            self.app.toast.show(f"加密快照已上传：{name}", "success")
            self.refresh_snapshots()

        self.app.run_bg(lambda: client.upload_snapshot(raw), done, self._fail)

    def refresh_snapshots(self) -> None:
        client = self._build_client()
        if client is None:
            return
        self._set_busy(True, "正在读取云端快照列表…")

        def done(items: list[dict]) -> None:
            self._set_busy(False)
            for w in self.snap_scroll.winfo_children():
                w.destroy()
            if not items:
                label(self.snap_scroll, "远端暂无加密快照", 12, "text3").pack(pady=36)
                return
            for idx, item in enumerate(items):
                if idx > 0:
                    divider(self.snap_scroll, pady=(2, 2))
                self._snapshot_row(item)

        self.app.run_bg(client.list_snapshots, done, self._fail)

    def _snapshot_row(self, item: dict) -> None:
        """Render one remote snapshot entry with its size, timestamp and restore action."""
        row = ctk.CTkFrame(self.snap_scroll, fg_color="transparent")
        row.pack(fill="x", pady=3)
        info = ctk.CTkFrame(row, fg_color="transparent")
        info.pack(side="left", fill="x", expand=True)
        label(info, item["name"], 12, weight="bold", anchor="w").pack(anchor="w")
        sz = f"{max(1, item['size'] // 1024)} KB" if item.get("size") else ""
        sub = " · ".join(p for p in (sz, item.get("modified", "")) if p)
        if sub:
            label(info, sub, 10, "text3", anchor="w").pack(anchor="w")
        button(row, "合并恢复", lambda n=item["name"]: self._restore_snapshot(n),
               "secondary", width=76, height=28, size=11).pack(side="right")

    def _restore_snapshot(self, name: str) -> None:
        client = self._build_client()
        if client is None:
            return
        pw = AskPasswordDialog.ask(self.app, "恢复加密快照", f"请输入快照「{name}」的主密码：", ok_text="下载并合并")
        if not pw:
            return
        self._set_busy(True, f"正在下载并解密快照 {name}…")

        def work() -> dict[str, int]:
            raw = client.download_snapshot(name)
            entries, deleted = Vault.decrypt_bytes(raw, pw)
            return self.app.vault.merge_remote(entries, deleted)

        def done(stats: dict[str, int]) -> None:
            self._set_busy(False)
            self.app.vault_changed()
            self.app.toast.show(
                f"已从快照恢复（新增 {stats['added']}，更新 {stats['updated']}）", "success", TOAST_ERROR_MS)

        def fail(exc: Exception) -> None:
            self._set_busy(False)
            msg = "快照主密码错误" if isinstance(exc, InvalidPassword) else str(exc)
            show_error(self.app, "恢复失败", msg)

        self.app.run_bg(work, done, fail)

    # ── local backups ────────────────────────────────────────────
    def _export_local(self) -> None:
        path = filedialog.asksaveasfilename(parent=self.app, title="导出本地加密备份",
                                             defaultextension=".spv",
                                             initialfile=time.strftime(BACKUP_FILENAME_FORMAT),
                                             filetypes=[("SecurePassGen 加密备份", "*.spv")])
        if not path:
            return
        self.app.vault.export_backup(path)
        self.app.toast.show("本地加密备份已导出", "success")

    def _import_local(self) -> None:
        path = filedialog.askopenfilename(parent=self.app, title="导入本地加密备份",
                                          filetypes=[("SecurePassGen 加密备份", "*.spv"), ("所有文件", "*.*")])
        if not path:
            return
        pw = AskPasswordDialog.ask(self.app, "导入加密备份", "请输入该备份文件的主密码：", ok_text="导入")
        if not pw:
            return
        self.app.run_bg(
            lambda: self.app.vault.import_backup(path, pw),
            lambda res: (
                self.app.vault_changed(),
                self.app.toast.show(f"已导入 {res[0]} 条，跳过重复 {res[1]} 条", "success", 3600),
            ),
            lambda exc: show_error(
                self.app, "导入失败", "主密码错误" if isinstance(exc, InvalidPassword) else str(exc)),
        )
