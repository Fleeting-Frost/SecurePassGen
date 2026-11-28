"""SSH key pair generation page."""

from __future__ import annotations

import os
from tkinter import filedialog

import customtkinter as ctk

from ...core import sshkeys
from ...core.generator import PassphraseOptions, generate_passphrase
from ...core.paths import ssh_dir
from ...platform import win32
from ..theme import C, mono
from ..widgets import Card, PasswordField, button, entry, label, option_menu
from . import Page

PASSPHRASE_WORDS = 4
GEN_BUTTON_TEXT = "🔑 生成密钥对"
TOAST_ERROR_MS = 4000


class SshPage(Page):
    """OpenSSH key pair generation, copy and on-disk saving."""

    def __init__(self, master, app):
        super().__init__(master, app)
        self.pair: sshkeys.KeyPair | None = None

        hdr = self.setup_header("SSH 密钥", "生成 OpenSSH 标准密钥对，用于 GitHub / GitLab / 服务器免密登录",
                                with_actions=True)
        button(hdr, "📁 打开 .ssh 目录", self.open_dir, "secondary", height=32).pack()

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        cfg = Card(self, "密钥参数", pad=16)
        cfg.grid(row=1, column=0, sticky="ew", padx=24, pady=(0, 12))
        self._build_params(cfg)

        res = Card(self, "生成结果", pad=16)
        res.grid(row=2, column=0, sticky="nsew", padx=24, pady=(0, 22))
        self.fp = label(res.head, "", 11, "text3")
        self.fp.pack(side="right")

        self.pub_box = self._key_block(res.body, "公钥 (.pub) — 添加到 GitHub 或服务器 ~/.ssh/authorized_keys", 66,
                                       [("📋 复制公钥", self.copy_pub)])
        self.priv_box = self._key_block(res.body, "私钥 — 请妥善保管，切勿泄露", 140,
                                        [("📋 复制私钥", self.copy_priv), ("💾 保存到文件…", self.save)])

    # ── construction ─────────────────────────────────────────────
    def _build_params(self, card: Card) -> None:
        """Build the algorithm / comment / passphrase parameter form."""
        g = ctk.CTkFrame(card.body, fg_color="transparent")
        g.pack(fill="x")
        g.grid_columnconfigure((1, 3), weight=1)
        label(g, "算法", 12, "text2").grid(row=0, column=0, sticky="w", padx=(0, 10))
        self.algo = option_menu(g, list(sshkeys.ALGORITHMS), width=200)
        self.algo.grid(row=0, column=1, sticky="w")
        label(g, "注释", 12, "text2").grid(row=0, column=2, sticky="w", padx=(20, 10))
        self.comment = entry(g, "例如 you@example.com")
        self.comment.grid(row=0, column=3, sticky="ew")
        label(g, "私钥口令", 12, "text2").grid(row=1, column=0, sticky="w", padx=(0, 10), pady=(12, 0))
        pr = ctk.CTkFrame(g, fg_color="transparent")
        pr.grid(row=1, column=1, columnspan=3, sticky="ew", pady=(12, 0))
        self.passphrase = PasswordField(pr, "可选：为私钥加密（自动英文输入）")
        self.passphrase.pack(side="left", fill="x", expand=True)
        button(pr, "生成口令", self._gen_passphrase, "secondary", width=90, height=38).pack(side="left", padx=(6, 0))
        self.gen_btn = button(pr, GEN_BUTTON_TEXT, self.generate, width=136, height=38)
        self.gen_btn.pack(side="left", padx=(12, 0))

    def _key_block(self, parent, title: str, height: int, actions: list[tuple[str, object]]) -> ctk.CTkTextbox:
        """Build a titled, read-only monospace text block with its action buttons."""
        top = ctk.CTkFrame(parent, fg_color="transparent")
        top.pack(fill="x", pady=(4, 6))
        label(top, title, 12, "text2", weight="bold").pack(side="left")
        for t, cmd in reversed(actions):
            button(top, t, cmd, "secondary", height=28, size=11).pack(side="right", padx=(6, 0))
        box = ctk.CTkTextbox(parent, height=height, corner_radius=8, border_width=1, border_color=C["border"],
                             fg_color=C["input"], text_color=C["text"], font=mono(11), wrap="char")
        box.pack(fill="both" if height > 80 else "x", expand=height > 80)
        box.configure(state="disabled")
        return box

    def _set_box(self, box: ctk.CTkTextbox, text: str) -> None:
        box.configure(state="normal")
        box.delete("1.0", "end")
        box.insert("1.0", text)
        box.configure(state="disabled")

    # ── generation ───────────────────────────────────────────────
    def _gen_passphrase(self) -> None:
        """Fill the passphrase field with a freshly generated one."""
        self.passphrase.set(generate_passphrase(PassphraseOptions(words=PASSPHRASE_WORDS)))
        if self.passphrase._masked:
            self.passphrase.toggle()

    def generate(self) -> None:
        algo, pp, comment = self.algo.get(), self.passphrase.get(), self.comment.get()
        self.gen_btn.configure(state="disabled", text="生成中…")
        self.app.run_bg(lambda: sshkeys.generate(algo, pp, comment), self._generated, self._generate_failed)

    def _generated(self, pair: sshkeys.KeyPair) -> None:
        """Display a freshly generated key pair."""
        self.pair = pair
        self.gen_btn.configure(state="normal", text=GEN_BUTTON_TEXT)
        self._set_box(self.pub_box, pair.public_key)
        self._set_box(self.priv_box, pair.private_key)
        self.fp.configure(text=f"{pair.algorithm} · {pair.fingerprint}")
        self.app.toast.show(f"{pair.algorithm} 密钥对已生成", "success")

    def _generate_failed(self, exc: Exception) -> None:
        self.gen_btn.configure(state="normal", text=GEN_BUTTON_TEXT)
        self.app.toast.show(f"生成失败：{exc}", "error")

    # ── actions ──────────────────────────────────────────────────
    def _need(self) -> bool:
        """Guard that a key pair exists before copy/save actions."""
        if not self.pair:
            self.app.toast.show("请先生成密钥对", "warning")
            return False
        return True

    def copy_pub(self) -> None:
        if self._need():
            self.app.clipboard_guard.copy(self.pair.public_key, "公钥", sensitive=False)

    def copy_priv(self) -> None:
        if self._need():
            self.app.clipboard_guard.copy(self.pair.private_key, "私钥")

    def save(self) -> None:
        if not self._need():
            return
        os.makedirs(ssh_dir(), exist_ok=True)
        path = filedialog.asksaveasfilename(parent=self.app, title="保存私钥（公钥将保存为同名 .pub）",
                                            initialdir=ssh_dir(), initialfile=self.pair.default_filename)
        if not path:
            return
        try:
            priv, pub = sshkeys.save(self.pair, path)
        except OSError as exc:
            self.app.toast.show(f"保存失败：{exc}", "error")
            return
        self.app.toast.show(f"已保存 {os.path.basename(priv)} 与 {os.path.basename(pub)}", "success", TOAST_ERROR_MS)

    def open_dir(self) -> None:
        os.makedirs(ssh_dir(), exist_ok=True)
        win32.open_path(ssh_dir())
