"""System tray icon (pystray) running on its own thread."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import TYPE_CHECKING

from PIL import Image

if TYPE_CHECKING:
    import pystray


class Tray:
    """Notification-area icon (pystray) driven by callbacks into the UI thread."""

    def __init__(self, image: Image.Image, title: str, *, on_toggle: Callable[[], None],
                 on_generate: Callable[[], None], on_vault: Callable[[], None],
                 on_lock_toggle: Callable[[], None], on_quit: Callable[[], None],
                 is_visible: Callable[[], bool], is_locked: Callable[[], bool],
                 hotkey_label: Callable[[], str],
                 on_health: Callable[[], None] | None = None) -> None:
        self._image = image
        self._title = title
        self._cb = dict(toggle=on_toggle, generate=on_generate, vault=on_vault, health=on_health,
                        lock=on_lock_toggle, quit=on_quit)
        self._is_visible = is_visible
        self._is_locked = is_locked
        self._hotkey_label = hotkey_label
        self._icon: pystray.Icon | None = None

    # ═══════════════════════ Menu ═══════════════════════
    def _menu(self) -> pystray.Menu:
        """Build the context menu; labels re-read live state every time the menu opens."""
        import pystray

        def act(name: str) -> Callable[[object, object], None]:
            return lambda icon, item: self._cb[name]()

        def toggle_text(item) -> str:
            hk = self._hotkey_label()
            base = "隐藏主界面" if self._is_visible() else "显示主界面"
            return f"{base}    {hk}" if hk else base

        items = [
            pystray.MenuItem(toggle_text, act("toggle"), default=True),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("生成强密码并复制", act("generate")),
            pystray.MenuItem("打开密码库", act("vault")),
        ]
        if self._cb.get("health") is not None:
            items.append(pystray.MenuItem("打开安全中心", act("health")))
        items.extend([
            pystray.MenuItem(lambda item: "解锁密码库" if self._is_locked() else "立即锁定密码库", act("lock")),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出 SecurePassGen", act("quit")),
        ])
        return pystray.Menu(*items)

    # ═══════════════════════ Lifecycle ═══════════════════════
    def start(self) -> bool:
        """Create the icon and pump it on a daemon thread; False when pystray is unavailable."""
        try:
            import pystray
            self._icon = pystray.Icon("SecurePassGen", self._image, self._title, self._menu())
            threading.Thread(target=self._run, name="tray", daemon=True).start()
            return True
        except Exception:
            self._icon = None
            return False

    def _run(self) -> None:
        """Thread body: run the icon's native message loop until stopped."""
        icon = self._icon
        if not icon:
            return
        try:
            icon.run()
        except Exception:
            if self._icon is icon:
                self._icon = None

    def refresh(self, locked: bool | None = None) -> None:
        """Update the tooltip to the current lock state and rebuild the menu."""
        if not self._icon:
            return
        try:
            if locked is not None:
                self._icon.title = f"{self._title} · {'已锁定' if locked else '已解锁'}"
            self._icon.update_menu()
        except Exception:
            pass

    def stop(self) -> None:
        """Remove the icon from the tray and drop the reference."""
        if self._icon:
            try:
                self._icon.stop()
            except Exception:
                pass
            self._icon = None

    # ═══════════════════════ Notifications ═══════════════════════
    def notify(self, message: str, title: str = "SecurePassGen") -> None:
        """Show a balloon notification from the tray icon."""
        if self._icon:
            try:
                self._icon.notify(message, title)
            except Exception:
                pass
