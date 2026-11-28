"""About page: developer credits, open-source promise & trusted download verification."""

from __future__ import annotations

import webbrowser
from typing import TYPE_CHECKING

import customtkinter as ctk
from PIL import Image

from ... import VERSION
from ..theme import C
from ..widgets import Card, button, divider, label
from . import Page

if TYPE_CHECKING:  # pragma: no cover - typing only, avoids the runtime app/pages import cycle
    from ..app import App

GITHUB_URL = "https://github.com/Fleeting-Frost"
SITE_URL = "https://www.lgdfort.com"
BBS_URL = "https://bbs.lgdfort.com"

# ── Named constants (magic numbers lifted out for readability) ──
RIGHT_COL_MIN_W = 310          # minimum width of the right-hand column
DEV_CARD_PAD = 22              # padding of the left developer card
SIDE_CARD_PAD = 18             # padding of the two right-hand cards
HERO_ICON_PX = 52              # app icon size in the developer hero block
HERO_TITLE_SIZE = 20
HERO_SUBTITLE_SIZE = 12
DEV_DIVIDER_PADY = (16, 14)
SECOND_DIVIDER_PADY = (14, 14)

INFO_TITLE_W = 86              # width of an info row's caption column
INFO_ROW_PADY = 5              # vertical padding of a single info row
COPY_BTN_W = 48                # width of an info row's copy button
COPY_BTN_H = 26
LINK_FONT = "Microsoft YaHei UI"
LINK_SIZE = 13
LINK_HEIGHT = 28

PLEDGE_WRAP = 460              # wraplength of the open-source pledge text
STAR_BTN_W = 188
STAR_BTN_H = 38
SITE_BTN_W = 194

TRUST_WRAP = 310               # wraplength shared by the trust-card texts
AUTH_SIZE = 12
AUTH_BTN_W = 100
AUTH_BTN_H = 24

SPEC_ITEM_SIZE = 12
SPEC_ITEM_PADY = 3


class AboutPage(Page):
    """About page: developer credits, open-source statement and download-source verification."""

    def __init__(self, master, app: App):
        super().__init__(master, app)

        self.setup_header("关于", "开源声明、开发者信息与官方可信下载核验")
        self.grid_columnconfigure(0, weight=3)
        self.grid_columnconfigure(1, weight=2, minsize=RIGHT_COL_MIN_W)
        self.grid_rowconfigure(1, weight=1)
        self.grid_rowconfigure(2, weight=1)

        # ── Left: Developer & Open-Source Statement ──
        dev = Card(self, pad=DEV_CARD_PAD)
        dev.grid(row=1, column=0, rowspan=2, sticky="nsew", padx=(24, 12), pady=(0, 22))
        self._build_developer_panel(dev)

        # ── Top-Right: Trusted Download Verification ──
        trust = Card(self, "⚠️  下载来源安全核验", pad=SIDE_CARD_PAD)
        trust.configure(border_color=C["warning"])
        trust.grid(row=1, column=1, sticky="nsew", padx=(0, 24), pady=(0, 12))
        self._build_trust_panel(trust)

        # ── Bottom-Right: Technical Security Specs ──
        spec = Card(self, "🔐  加密与隐私架构", pad=SIDE_CARD_PAD)
        spec.grid(row=2, column=1, sticky="nsew", padx=(0, 24), pady=(0, 22))
        self._build_spec_panel(spec)

    # ═══════════════════════════ Panel builders ═══════════════════════════
    def _build_developer_panel(self, card: Card) -> None:
        """Fill the developer card: hero block, info rows, open-source pledge and CTAs."""
        hero = ctk.CTkFrame(card.body, fg_color="transparent")
        hero.pack(fill="x")
        try:
            img = Image.open(self.app.icon_file)
            ctk.CTkLabel(hero, text="", image=ctk.CTkImage(img, img, size=(HERO_ICON_PX, HERO_ICON_PX))).pack(
                side="left")
        except Exception:
            pass
        htxt = ctk.CTkFrame(hero, fg_color="transparent")
        htxt.pack(side="left", padx=(14, 0))
        label(htxt, f"SecurePassGen  v{VERSION}", HERO_TITLE_SIZE, weight="bold").pack(anchor="w")
        label(htxt, "开源免费 · 安全合规 · 注重隐私的桌面密码管理套件", HERO_SUBTITLE_SIZE, "text2").pack(
            anchor="w", pady=(2, 0))

        divider(card.body, pady=DEV_DIVIDER_PADY)

        self._add_info_row(card.body, "开发者", "FleetingFrost")
        self._add_info_row(card.body, "GitHub", GITHUB_URL, GITHUB_URL)
        self._add_info_row(card.body, "官方站点", "www.lgdfort.com", SITE_URL)

        divider(card.body, pady=SECOND_DIVIDER_PADY)

        pledge = ctk.CTkFrame(card.body, fg_color=C["card2"], corner_radius=10)
        pledge.pack(fill="x")
        label(
            pledge,
            "本代码完全开源且免费，我们确保安全和合规以及注重隐私。\n你的 Star 支持是我们产出的最大动力！",
            13,
            "text",
            justify="left",
            wraplength=PLEDGE_WRAP,
        ).pack(anchor="w", padx=16, pady=14)

        ctas = ctk.CTkFrame(card.body, fg_color="transparent")
        ctas.pack(fill="x", pady=(18, 0))
        button(ctas, "⭐ 前往 GitHub 点亮 Star", lambda: self._open_url(GITHUB_URL), width=STAR_BTN_W,
               height=STAR_BTN_H).pack(side="left")
        button(ctas, "🌐 访问官网 www.lgdfort.com", lambda: self._open_url(SITE_URL), "secondary",
               width=SITE_BTN_W, height=STAR_BTN_H).pack(side="left", padx=(10, 0))

    def _build_trust_panel(self, card: Card) -> None:
        """Fill the download-verification card with the warning text and the authorized source."""
        label(
            card.body,
            "请注意你下载本软件的位置：本软件不建议在非 GitHub 位置下载，除非其为我们的授权发布站点。",
            12,
            "text",
            wraplength=TRUST_WRAP,
            justify="left",
        ).pack(anchor="w", pady=(0, 12))

        auth_box = ctk.CTkFrame(card.body, fg_color=C["card2"], corner_radius=10)
        auth_box.pack(fill="x")
        ar1 = ctk.CTkFrame(auth_box, fg_color="transparent")
        ar1.pack(fill="x", padx=12, pady=(10, 4))
        label(ar1, "授权站点：", 12, "text2").pack(side="left")
        self._add_link_button(ar1, "bbs.lgdfort.com", BBS_URL, AUTH_SIZE, weight="bold",
                              width=AUTH_BTN_W, height=AUTH_BTN_H)
        ar2 = ctk.CTkFrame(auth_box, fg_color="transparent")
        ar2.pack(fill="x", padx=12, pady=(2, 10))
        label(ar2, "授权账号：", 12, "text2").pack(side="left")
        label(ar2, "Fading Firework  (UID=1)", 12, "warning", weight="bold").pack(side="left")

        label(card.body, "请务必辨别下载来源可信，谨防第三方二次篡改或植入恶意程序。",
              11, "text3", wraplength=TRUST_WRAP, justify="left").pack(anchor="w", pady=(12, 0))

    def _build_spec_panel(self, card: Card) -> None:
        """Fill the encryption/privacy architecture card with the bullet list."""
        for item in (
            "• 密钥派生：Scrypt (N=2¹⁷, r=8, p=1)",
            "• 加密算法：AES-256-GCM 认证加密",
            "• 云端同步：WebDAV 强制仅传输密文 .spv",
            "• 输入防护：密码输入框自动禁用中文输入法",
            "• 剪贴板隔离：排除 Win+V 历史与云同步并定时清空",
        ):
            label(card.body, item, SPEC_ITEM_SIZE, "text2", anchor="w").pack(anchor="w", pady=SPEC_ITEM_PADY)

    # ═══════════════════════════ Widget helpers ═══════════════════════════
    def _add_info_row(self, master: ctk.CTkFrame, title: str, value: str, url: str | None = None) -> None:
        """Add one caption/value info row, rendered as a hyperlink (plus copy button) when `url`."""
        r = ctk.CTkFrame(master, fg_color="transparent")
        r.pack(fill="x", pady=INFO_ROW_PADY)
        label(r, title, 12, "text3", width=INFO_TITLE_W, anchor="w").pack(side="left")
        if url:
            self._add_link_button(r, value, url, LINK_SIZE, fill=True)
            button(r, "复制", lambda v=value: self.app.clipboard_guard.copy(v, title, sensitive=False),
                   "ghost", width=COPY_BTN_W, height=COPY_BTN_H, size=11).pack(side="right")
        else:
            label(r, value, 13, weight="bold", anchor="w").pack(side="left")

    def _add_link_button(self, master: ctk.CTkFrame, text: str, url: str, size: int,
                         weight: str = "normal", width: int = 0, height: int = LINK_HEIGHT,
                         fill: bool = False) -> ctk.CTkButton:
        """Create a transparent, underlined hyperlink-style button that opens `url`."""
        kw: dict = {"width": width} if width else {}
        btn = ctk.CTkButton(
            master,
            text=text,
            fg_color="transparent",
            hover_color=C["hover"],
            text_color=C["primary"],
            height=height,
            anchor="w",
            font=(LINK_FONT, size, weight, "underline"),
            command=lambda u=url: self._open_url(u),
            **kw,
        )
        if fill:
            btn.pack(side="left", fill="x", expand=True)
        else:
            btn.pack(side="left")
        return btn

    def _open_url(self, url: str) -> None:
        """Open `url` in the system default browser."""
        webbrowser.open(url)
