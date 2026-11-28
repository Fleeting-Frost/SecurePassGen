"""Code license & open-source derivative attribution page."""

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

LICENSE_TEXT = (
    "SecurePassGen 开放源代码许可证书\n"
    "发布方 / 原作者：FleetingFrost\n"
    f"代码来源：{GITHUB_URL}  |  {SITE_URL}\n\n"
    "1. 无限制开发授权：\n"
    "   本代码证书颁发对开发没有任何限制。任何个人、团队或组织均可自由使用、"
    "阅读、修改、二次开发、编译、集成及分发本软件源代码与衍生作品。\n\n"
    "2. 修改版本差异标识要求：\n"
    "   任何修改版本或衍生作品在发布、展示或分发时，必须明确标识其与本原版代码产品"
    "的具体差异（包括但不限于功能增删、加密或安全逻辑变更），不得混淆或冒充原版产品。\n\n"
    "3. 代码来源署名要求：\n"
    "   任何修改版本及衍生作品必须在软件界面显著位置、说明文档与源码注释中"
    f"明确注明原始代码来源：{GITHUB_URL}（作者：FleetingFrost，官网：{SITE_URL}）。"
)

# ── Named constants (magic numbers lifted out for readability) ──
RIGHT_COL_MIN_W = 310          # minimum width of the right-hand column
CERT_CARD_PAD = 22             # padding of the left certificate card
SIDE_CARD_PAD = 18             # padding of the two right-hand cards
HERO_ICON_PX = 48              # app icon size in the certificate hero block
CERT_TITLE_SIZE = 19
CERT_SUBTITLE_SIZE = 12
CERT_DIVIDER_PADY = (14, 14)

CLAUSE_PADX = 14               # inner horizontal padding of a clause box
CLAUSE_TITLE_PADY = (10, 2)    # vertical padding of a clause title
CLAUSE_DESC_PADY = (0, 10)     # vertical padding of a clause description
CLAUSE_GAP = 10                # vertical gap between clause boxes
CLAUSE_WRAP = 480              # wraplength of a clause description
CLAUSE_TITLE_SIZE = 13
CLAUSE_DESC_SIZE = 12

ACTION_BTN_H = 36              # shared height of the certificate action buttons
COPY_BTN_W = 164
REPO_BTN_W = 140
SITE_BTN_W = 104
ACTIONS_PADY = (8, 0)
ACTIONS_GAP = 10               # horizontal gap between action buttons

ITEM_WRAP = 310                # wraplength shared by the right-hand bullet lists
ITEM_SIZE = 12
ITEM_PADY = 4


class LicensePage(Page):
    """License page: the open-source certificate plus granted rights and attribution duties."""

    def __init__(self, master, app: App):
        super().__init__(master, app)

        self.setup_header("代码许可", "开放源代码授权证书 · 无限制开发许可与衍生版本标识规范")
        self.grid_columnconfigure(0, weight=3)
        self.grid_columnconfigure(1, weight=2, minsize=RIGHT_COL_MIN_W)
        self.grid_rowconfigure(1, weight=1)
        self.grid_rowconfigure(2, weight=1)

        # ── Left: License Certificate ──
        cert = Card(self, pad=CERT_CARD_PAD)
        cert.grid(row=1, column=0, rowspan=2, sticky="nsew", padx=(24, 12), pady=(0, 22))
        self._build_certificate_panel(cert)

        # ── Top-Right: Unrestricted Permissions ──
        rights = Card(self, "✅  授权权利（无限制开发）", pad=SIDE_CARD_PAD)
        rights.configure(border_color=C["success"])
        rights.grid(row=1, column=1, sticky="nsew", padx=(0, 24), pady=(0, 12))
        self._build_rights_panel(rights)

        # ── Bottom-Right: Mandatory Attribution & Diff Obligations ──
        obligations = Card(self, "⚠️  修改版本必须履行的义务", pad=SIDE_CARD_PAD)
        obligations.configure(border_color=C["warning"])
        obligations.grid(row=2, column=1, sticky="nsew", padx=(0, 24), pady=(0, 22))
        self._build_obligations_panel(obligations)

    # ═══════════════════════════ Panel builders ═══════════════════════════
    def _build_certificate_panel(self, card: Card) -> None:
        """Fill the certificate card: hero block, the three clauses and the action row."""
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
        label(htxt, "SecurePassGen 开源代码授权证书", CERT_TITLE_SIZE, weight="bold").pack(anchor="w")
        label(htxt, f"版本 v{VERSION} · 颁发方：FleetingFrost · 无限制开放开发许可", CERT_SUBTITLE_SIZE,
              "primary").pack(anchor="w", pady=(2, 0))

        divider(card.body, pady=CERT_DIVIDER_PADY)

        self._add_clause(
            card.body,
            "一、无限制开发授权",
            "本代码证书颁发没有任何开发限制。任何个人、团队或组织均可自由使用、研究、修改、二次开发、编译及分发本软件代码。",
        )
        self._add_clause(
            card.body,
            "二、修改版本必须明确标识产品差异",
            "若对本代码进行修改、裁剪或功能扩展后重新发布，必须在发布页、更新说明及软件内明确标识修改版本与本原版代码产品的具体差异，不得冒充原版。",
        )
        self._add_clause(
            card.body,
            "三、必须明确标明原始代码来源",
            f"任何修改版本或衍生作品均需清晰标明原始代码来源：FleetingFrost（GitHub：{GITHUB_URL} · 官网：www.lgdfort.com）。",
        )

        actions = ctk.CTkFrame(card.body, fg_color="transparent")
        actions.pack(fill="x", pady=ACTIONS_PADY)
        button(actions, "📋 复制代码许可声明", self._copy_license, width=COPY_BTN_W,
               height=ACTION_BTN_H).pack(side="left")
        button(actions, "🔗 访问源码仓库", lambda: self._open_url(GITHUB_URL), "secondary",
               width=REPO_BTN_W, height=ACTION_BTN_H).pack(side="left", padx=(ACTIONS_GAP, 0))
        button(actions, "🌐 官方网站", lambda: self._open_url(SITE_URL), "ghost",
               width=SITE_BTN_W, height=ACTION_BTN_H).pack(side="left", padx=(6, 0))

    def _build_rights_panel(self, card: Card) -> None:
        """Fill the granted-rights card with the unrestricted-permission bullet list."""
        self._add_bullets(card.body, (
            "• 自由使用：可用于个人、学习、科研或商业项目",
            "• 自由修改：允许任意修改源码、重构架构与定制界面",
            "• 自由扩展：允许新增功能模块与二次开发集成",
            "• 自由分发：允许以源码或编译产物形式自由传播",
            "• 零开发限制：不收取许可费用，无功能或规模限制",
        ))

    def _build_obligations_panel(self, card: Card) -> None:
        """Fill the obligations card with the mandatory attribution bullet list."""
        self._add_bullets(card.body, (
            "• 明确差异：清楚说明修改版与本代码产品的功能及安全差异",
            "• 标明来源：保留并显著展示原作者 FleetingFrost 及 GitHub 链接",
            "• 区分标识：修改版需使用独立的版本/修改标注，避免误导用户",
            "• 来源可查：保留原仓库地址 https://github.com/Fleeting-Frost",
        ))

    # ═══════════════════════════ Widget helpers ═══════════════════════════
    def _add_clause(self, master: ctk.CTkFrame, title_txt: str, desc: str) -> None:
        """Add one clause box: a bold title above its wrapped description."""
        box = ctk.CTkFrame(master, fg_color=C["card2"], corner_radius=10)
        box.pack(fill="x", pady=(0, CLAUSE_GAP))
        label(box, title_txt, CLAUSE_TITLE_SIZE, "text", weight="bold", anchor="w").pack(
            anchor="w", padx=CLAUSE_PADX, pady=CLAUSE_TITLE_PADY)
        label(box, desc, CLAUSE_DESC_SIZE, "text2", anchor="w", justify="left", wraplength=CLAUSE_WRAP).pack(
            anchor="w", padx=CLAUSE_PADX, pady=CLAUSE_DESC_PADY)

    def _add_bullets(self, master: ctk.CTkFrame, items: tuple[str, ...]) -> None:
        """Stack `items` as wrapped bullet lines inside a right-hand card."""
        for item in items:
            label(master, item, ITEM_SIZE, "text2", anchor="w", wraplength=ITEM_WRAP, justify="left").pack(
                anchor="w", pady=ITEM_PADY)

    def _open_url(self, url: str) -> None:
        """Open `url` in the system default browser."""
        webbrowser.open(url)

    def _copy_license(self) -> None:
        """Copy the license statement to the clipboard (never treated as sensitive)."""
        self.app.clipboard_guard.copy(LICENSE_TEXT, "代码许可声明", sensitive=False)
