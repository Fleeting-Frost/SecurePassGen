"""Windows integration via ctypes: clipboard, global hotkey, single instance, autostart, idle time, focus."""

from __future__ import annotations

import base64
import ctypes
import os
import struct
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from ctypes import wintypes
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import tkinter

IS_WINDOWS = sys.platform == "win32"


# ═══════════════════════ Win32 bindings ═══════════════════════
user32: ctypes.CDLL | None = None
kernel32: ctypes.CDLL | None = None
imm32: ctypes.CDLL | None = None
crypt32: ctypes.CDLL | None = None
_dwmapi: ctypes.CDLL | None = None

if IS_WINDOWS:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    imm32 = ctypes.WinDLL("imm32", use_last_error=True)
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)

    def _sig(fn, res, *args):
        fn.restype = res
        fn.argtypes = list(args)

    # ctypes structures shared by the DPAPI and idle-time entry points
    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

    # clipboard
    _sig(user32.OpenClipboard, wintypes.BOOL, wintypes.HWND)
    _sig(user32.CloseClipboard, wintypes.BOOL)
    _sig(user32.EmptyClipboard, wintypes.BOOL)
    _sig(user32.SetClipboardData, wintypes.HANDLE, wintypes.UINT, wintypes.HANDLE)
    _sig(user32.GetClipboardData, wintypes.HANDLE, wintypes.UINT)
    _sig(user32.IsClipboardFormatAvailable, wintypes.BOOL, wintypes.UINT)
    _sig(user32.RegisterClipboardFormatW, wintypes.UINT, wintypes.LPCWSTR)
    _sig(kernel32.GlobalAlloc, wintypes.HGLOBAL, wintypes.UINT, ctypes.c_size_t)
    _sig(kernel32.GlobalLock, wintypes.LPVOID, wintypes.HGLOBAL)
    _sig(kernel32.GlobalUnlock, wintypes.BOOL, wintypes.HGLOBAL)
    _sig(kernel32.GlobalFree, wintypes.HGLOBAL, wintypes.HGLOBAL)
    # hotkey / messages
    _sig(user32.RegisterHotKey, wintypes.BOOL, wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT)
    _sig(user32.UnregisterHotKey, wintypes.BOOL, wintypes.HWND, ctypes.c_int)
    _sig(user32.GetMessageW, ctypes.c_int, ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT)
    _sig(user32.PeekMessageW, wintypes.BOOL, ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT,
         wintypes.UINT, wintypes.UINT)
    _sig(user32.PostThreadMessageW, wintypes.BOOL, wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    _sig(kernel32.GetCurrentThreadId, wintypes.DWORD)
    # sync objects
    _sig(kernel32.CreateMutexW, wintypes.HANDLE, wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    _sig(kernel32.CreateEventW, wintypes.HANDLE, wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
    _sig(kernel32.SetEvent, wintypes.BOOL, wintypes.HANDLE)
    _sig(kernel32.WaitForSingleObject, wintypes.DWORD, wintypes.HANDLE, wintypes.DWORD)
    _sig(kernel32.CloseHandle, wintypes.BOOL, wintypes.HANDLE)
    # windows / focus
    _sig(user32.AllowSetForegroundWindow, wintypes.BOOL, wintypes.DWORD)
    _sig(user32.GetForegroundWindow, wintypes.HWND)
    _sig(user32.SetForegroundWindow, wintypes.BOOL, wintypes.HWND)
    _sig(user32.BringWindowToTop, wintypes.BOOL, wintypes.HWND)
    _sig(user32.ShowWindow, wintypes.BOOL, wintypes.HWND, ctypes.c_int)
    _sig(user32.IsIconic, wintypes.BOOL, wintypes.HWND)
    _sig(user32.GetParent, wintypes.HWND, wintypes.HWND)
    _sig(user32.GetAncestor, wintypes.HWND, wintypes.HWND, wintypes.UINT)
    _sig(user32.GetWindowThreadProcessId, wintypes.DWORD, wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    _sig(user32.AttachThreadInput, wintypes.BOOL, wintypes.DWORD, wintypes.DWORD, wintypes.BOOL)
    _sig(user32.GetAsyncKeyState, ctypes.c_short, ctypes.c_int)
    _sig(user32.GetFocus, wintypes.HWND)
    _sig(user32.GetWindowLongW, ctypes.c_long, wintypes.HWND, ctypes.c_int)
    _sig(user32.SetWindowLongW, ctypes.c_long, wintypes.HWND, ctypes.c_int, ctypes.c_long)
    _sig(user32.SetLayeredWindowAttributes, wintypes.BOOL, wintypes.HWND, wintypes.COLORREF,
         ctypes.c_ubyte, wintypes.DWORD)
    _sig(user32.SetWindowDisplayAffinity, wintypes.BOOL, wintypes.HWND, wintypes.DWORD)
    _sig(user32.SendMessageW, ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
         wintypes.WPARAM, wintypes.LPARAM)
    _sig(user32.RedrawWindow, wintypes.BOOL, wintypes.HWND, ctypes.c_void_p,
         wintypes.HANDLE, wintypes.UINT)
    _sig(user32.ReleaseCapture, wintypes.BOOL)
    _sig(user32.SetWindowPos, wintypes.BOOL, wintypes.HWND, wintypes.HWND,
         ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT)
    _sig(user32.GetCursorPos, wintypes.BOOL, ctypes.POINTER(wintypes.POINT))
    _sig(user32.GetWindowRect, wintypes.BOOL, wintypes.HWND, ctypes.POINTER(wintypes.RECT))
    # IME (imm32)
    _sig(imm32.ImmGetContext, wintypes.HANDLE, wintypes.HWND)
    _sig(imm32.ImmReleaseContext, wintypes.BOOL, wintypes.HWND, wintypes.HANDLE)
    _sig(imm32.ImmSetOpenStatus, wintypes.BOOL, wintypes.HANDLE, wintypes.BOOL)
    _sig(imm32.ImmSetConversionStatus, wintypes.BOOL, wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD)
    _sig(imm32.ImmAssociateContextEx, wintypes.BOOL, wintypes.HWND, wintypes.HANDLE, wintypes.DWORD)
    # DPAPI (crypt32)
    _sig(crypt32.CryptProtectData, wintypes.BOOL, ctypes.POINTER(DATA_BLOB), wintypes.LPCWSTR,
         ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DATA_BLOB))
    _sig(crypt32.CryptUnprotectData, wintypes.BOOL, ctypes.POINTER(DATA_BLOB), ctypes.c_void_p,
         ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DATA_BLOB))
    _sig(kernel32.LocalFree, wintypes.HLOCAL, wintypes.HLOCAL)
    # idle
    _sig(user32.GetLastInputInfo, wintypes.BOOL, ctypes.POINTER(LASTINPUTINFO))
    _sig(kernel32.GetTickCount, wintypes.DWORD)
    # dwm (glass / rounded corners) — optional, absent on old systems
    try:
        _dwmapi = ctypes.WinDLL("dwmapi")
        _sig(_dwmapi.DwmSetWindowAttribute, ctypes.c_long, wintypes.HWND, wintypes.DWORD,
             ctypes.c_void_p, wintypes.DWORD)
    except Exception:
        _dwmapi = None


# ═══════════════════════ Error handling ═══════════════════════
@contextmanager
def _best_effort() -> Iterator[None]:
    """Swallow incidental Win32 failures for cosmetic calls only.

    Never use this for security-relevant paths (DPAPI, clipboard isolation,
    capture protection, hotkey registration): those must surface their errors.
    """
    try:
        yield
    except Exception:
        pass


# ═══════════════════════ Clipboard ═══════════════════════
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

# Win10 1809+ clipboard formats that keep a copied secret out of history, cloud sync
# and clipboard-monitor processing. Written alongside the text entry itself.
_CLIPBOARD_EXCLUSIONS: tuple[tuple[str, bytes], ...] = (
    ("ExcludeClipboardContentFromMonitorProcessing", b"\x00"),
    ("CanIncludeInClipboardHistory", struct.pack("<I", 0)),
    ("CanUploadToCloudClipboard", struct.pack("<I", 0)),
)


def _open_clipboard() -> bool:
    """Retry OpenClipboard briefly (another process may hold it) and report success."""
    for _ in range(25):
        if user32.OpenClipboard(None):
            return True
        time.sleep(0.02)
    return False


def _global_copy(data: bytes) -> int:
    """Move `data` into a movable global memory block and return its handle."""
    h = kernel32.GlobalAlloc(GMEM_MOVABLE, len(data))
    if not h:
        raise MemoryError("GlobalAlloc failed")
    p = kernel32.GlobalLock(h)
    ctypes.memmove(p, data, len(data))
    kernel32.GlobalUnlock(h)
    return h


def _exclude_from_clipboard_features() -> None:
    """Tag the clipboard entry just placed with the privacy formats above."""
    for name, payload in _CLIPBOARD_EXCLUSIONS:
        fmt = user32.RegisterClipboardFormatW(name)
        if fmt:
            hh = _global_copy(payload)
            if not user32.SetClipboardData(fmt, hh):
                kernel32.GlobalFree(hh)


def set_clipboard_text(text: str, sensitive: bool = True) -> bool:
    """Copy text. Sensitive data is excluded from Win+V history, cloud sync and clipboard monitors."""
    if not IS_WINDOWS or not _open_clipboard():
        return False
    try:
        user32.EmptyClipboard()
        h = _global_copy(text.encode("utf-16-le") + b"\x00\x00")
        if not user32.SetClipboardData(CF_UNICODETEXT, h):
            kernel32.GlobalFree(h)
            return False
        if sensitive:
            _exclude_from_clipboard_features()
        return True
    finally:
        user32.CloseClipboard()


def get_clipboard_text() -> str | None:
    """Return the current clipboard text, or None when unavailable."""
    if not IS_WINDOWS or not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
        return None
    if not _open_clipboard():
        return None
    try:
        h = user32.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return None
        p = kernel32.GlobalLock(h)
        if not p:
            return None
        try:
            return ctypes.wstring_at(p)
        finally:
            kernel32.GlobalUnlock(h)
    finally:
        user32.CloseClipboard()


def clear_clipboard_if(text: str) -> bool:
    """Clear clipboard only if it still holds `text` (don't clobber something the user copied later)."""
    if not IS_WINDOWS or get_clipboard_text() != text:
        return False
    if not _open_clipboard():
        return False
    try:
        return bool(user32.EmptyClipboard())
    finally:
        user32.CloseClipboard()


# ═══════════════════════ Global hotkey ═══════════════════════
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
WM_HOTKEY, WM_QUIT, WM_USER, PM_NOREMOVE = 0x0312, 0x0012, 0x0400, 0x0000
ERROR_HOTKEY_ALREADY_REGISTERED = 1409
HOTKEY_ID = 1
ERROR_ACCESS_DENIED = 5

_MODS = {"alt": MOD_ALT, "ctrl": MOD_CONTROL, "control": MOD_CONTROL, "shift": MOD_SHIFT, "win": MOD_WIN}
_MOD_ORDER = (("Ctrl", MOD_CONTROL), ("Alt", MOD_ALT), ("Shift", MOD_SHIFT), ("Win", MOD_WIN))
_KEYS = {**{chr(c): c for c in range(0x41, 0x5B)}, **{str(d): 0x30 + d for d in range(10)},
         **{f"F{i}": 0x6F + i for i in range(1, 13)},
         "SPACE": 0x20, "TAB": 0x09, "ENTER": 0x0D, "ESC": 0x1B, "INSERT": 0x2D, "DELETE": 0x2E,
         "HOME": 0x24, "END": 0x23, "PAGEUP": 0x21, "PAGEDOWN": 0x22, "`": 0xC0}
VK_TO_NAME = {vk: (name.title() if len(name) > 1 else name) for name, vk in _KEYS.items()}


def current_modifiers() -> list[str]:
    """Return currently held modifier key names in canonical order."""
    if not IS_WINDOWS:
        return []
    mods = []
    for name, vks in (("Ctrl", (0x11,)), ("Alt", (0x12,)), ("Shift", (0x10,)), ("Win", (0x5B, 0x5C))):
        if any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in vks):
            mods.append(name)
    return mods


def parse_hotkey(spec: str) -> tuple[int, int, str]:
    """Parse 'Alt+S' / 'ctrl + shift + f1' → (modifiers, vk, normalized text)."""
    parts = [p.strip() for p in spec.replace(" ", "").split("+") if p.strip()]
    if len(parts) < 2:
        raise ValueError("快捷键需包含修饰键和按键，例如 Alt+S")
    mods = 0
    for p in parts[:-1]:
        m = _MODS.get(p.lower())
        if m is None:
            raise ValueError(f"无效的修饰键: {p}")
        mods |= m
    key = parts[-1].upper()
    if key not in _KEYS:
        raise ValueError(f"不支持的按键: {parts[-1]}")
    text = "+".join([name for name, bit in _MOD_ORDER if mods & bit] + [key.title() if len(key) > 1 else key])
    return mods, _KEYS[key], text


def _hotkey_error(err: int, text: str) -> str:
    """Translate a RegisterHotKey failure code into a user-facing message."""
    if err == ERROR_HOTKEY_ALREADY_REGISTERED:
        return f"{text} 已被其他程序占用"
    if err == ERROR_ACCESS_DENIED:
        return f"当前环境权限受限，无法注册 {text}"
    return f"注册 {text} 失败 (错误码 {err})"


class GlobalHotkey:
    """System-wide hotkey served by a dedicated message-loop thread."""

    def __init__(self, callback: Callable[[], None]):
        self._callback = callback
        self._thread: threading.Thread | None = None
        self._tid: int | None = None
        self.active_spec = ""

    def start(self, spec: str) -> tuple[bool, str]:
        """Register `spec` system-wide; returns (ok, message-or-normalized-text)."""
        self.stop()
        if not IS_WINDOWS:
            return False, "仅支持 Windows"
        try:
            mods, vk, text = parse_hotkey(spec)
        except ValueError as exc:
            return False, str(exc)
        ready = threading.Event()
        result: dict = {}
        t = threading.Thread(target=self._serve, args=(mods, vk, ready, result),
                             name="global-hotkey", daemon=True)
        t.start()
        ready.wait(3)
        if result.get("ok"):
            self._thread, self._tid, self.active_spec = t, result["tid"], text
            return True, text
        return False, _hotkey_error(result.get("err", 0), text)

    def stop(self) -> None:
        """Unregister the hotkey and shut its message-loop thread down."""
        if self._tid:
            user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
            if self._thread:
                self._thread.join(1.0)
        self._thread, self._tid, self.active_spec = None, None, ""

    def _serve(self, mods: int, vk: int, ready: threading.Event, result: dict) -> None:
        """Own the hotkey thread's message queue: register, then dispatch WM_HOTKEY."""
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, WM_USER, WM_USER, PM_NOREMOVE)  # create queue
        result["tid"] = kernel32.GetCurrentThreadId()
        result["ok"] = bool(user32.RegisterHotKey(None, HOTKEY_ID, mods | MOD_NOREPEAT, vk))
        result["err"] = ctypes.get_last_error()
        ready.set()
        if not result["ok"]:
            return
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY:
                    try:
                        self._callback()
                    except Exception:
                        pass
        finally:
            user32.UnregisterHotKey(None, HOTKEY_ID)


# ═══════════════════════ Single instance ═══════════════════════
ERROR_ALREADY_EXISTS = 183
ASFW_ANY = 0xFFFFFFFF


class SingleInstance:
    """Named mutex + auto-reset event: a second launch asks the first one to show its window."""

    def __init__(self, name: str):
        self.already_running = False
        self._mutex: int | None = None
        self._event: int | None = None
        self._stop = threading.Event()
        if not IS_WINDOWS:
            return
        self._mutex = kernel32.CreateMutexW(None, False, f"Local\\{name}.Instance")
        self.already_running = ctypes.get_last_error() == ERROR_ALREADY_EXISTS
        self._event = kernel32.CreateEventW(None, False, False, f"Local\\{name}.Activate")

    def activate_existing(self) -> None:
        """Ask the already-running instance to bring its window to the front."""
        if self._event:
            user32.AllowSetForegroundWindow(ASFW_ANY)
            kernel32.SetEvent(self._event)

    def listen(self, callback: Callable[[], None]) -> None:
        """Run `callback` on a watcher thread whenever another launch signals us."""
        if not self._event:
            return

        def run():
            while not self._stop.is_set():
                if kernel32.WaitForSingleObject(self._event, 400) == 0:
                    callback()

        threading.Thread(target=run, name="instance-listener", daemon=True).start()

    def close(self) -> None:
        """Release the mutex and event handles."""
        self._stop.set()
        for h in (self._event, self._mutex):
            if h:
                kernel32.CloseHandle(h)
        self._event = self._mutex = None


# ═══════════════════════ Autostart ═══════════════════════
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def autostart_command() -> str:
    """Command line written to the Run key (pythonw when running from source)."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --minimized'
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    from ..core.paths import main_script
    return f'"{pyw if os.path.exists(pyw) else exe}" "{main_script()}" --minimized'


def is_autostart_enabled(name: str) -> bool:
    """True when the Run key already carries our startup entry."""
    if not IS_WINDOWS:
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, name)
            return True
    except OSError:
        return False


def set_autostart(name: str, enabled: bool) -> None:
    """Create or remove the per-user Run key entry for `name`."""
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if enabled:
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(k, name)
            except FileNotFoundError:
                pass


# ═══════════════════════ Focus & session ═══════════════════════
GA_ROOT = 2


def idle_seconds() -> float:
    """Seconds since the last keyboard/mouse input anywhere in the session."""
    if not IS_WINDOWS:
        return 0.0
    lii = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
    if not user32.GetLastInputInfo(ctypes.byref(lii)):
        return 0.0
    return ((kernel32.GetTickCount() - lii.dwTime) & 0xFFFFFFFF) / 1000.0


def toplevel_hwnd(tk_widget: tkinter.Misc) -> int:
    """Return the real top-level HWND backing a Tk widget."""
    hwnd = tk_widget.winfo_id()
    if IS_WINDOWS:
        return user32.GetAncestor(hwnd, GA_ROOT) or user32.GetParent(hwnd) or hwnd
    return hwnd


def is_foreground(hwnd: int) -> bool:
    """True when `hwnd` is the window currently owning foreground focus."""
    return IS_WINDOWS and user32.GetForegroundWindow() == hwnd


def is_app_foreground() -> bool:
    """Return True if any top-level window of this process currently has foreground focus."""
    if not IS_WINDOWS:
        return False
    fg = user32.GetForegroundWindow()
    if not fg:
        return False
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(fg, ctypes.byref(pid))
    return pid.value == os.getpid()


def set_app_user_model_id(app_id: str) -> None:
    """Pin the process AppUserModelID so taskbar pins and notifications group correctly."""
    if IS_WINDOWS:
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
        except Exception:
            pass


def restrict_to_current_user(path: str) -> None:
    """Restrict file ACL to the current user (OpenSSH refuses world-readable private keys)."""
    if not IS_WINDOWS:
        os.chmod(path, 0o600)
        return
    user = os.environ.get("USERNAME")
    if user:
        subprocess.run(["icacls", path, "/inheritance:r", "/grant:r", f"{user}:F"],
                       capture_output=True, creationflags=0x08000000, check=False)


def open_path(path: str) -> None:
    """Open `path` with its default Windows handler (Explorer for directories)."""
    os.startfile(path)  # type: ignore[attr-defined]


# ═══════════════════════ IME control ═══════════════════════
IACE_DEFAULT = 0x0010


def set_ime_enabled(hwnd: int, enabled: bool) -> None:
    """Disable or restore the Windows IME on an HWND (forces English input when disabled)."""
    if not IS_WINDOWS or not hwnd:
        return
    with _best_effort():
        if enabled:
            imm32.ImmAssociateContextEx(hwnd, None, IACE_DEFAULT)
        else:
            _disable_ime(hwnd)


def _disable_ime(hwnd: int) -> None:
    """Close the IME on `hwnd` and detach its input context entirely."""
    himc = imm32.ImmGetContext(hwnd)
    if himc:
        imm32.ImmSetOpenStatus(himc, False)
        imm32.ImmSetConversionStatus(himc, 0, 0)
        imm32.ImmReleaseContext(hwnd, himc)
    imm32.ImmAssociateContextEx(hwnd, None, 0)


def apply_widget_ime(widget: tkinter.Misc | None, enabled: bool) -> None:
    """Apply IME enable/disable across a Tk widget and its owning window HWNDs."""
    if not IS_WINDOWS or widget is None:
        return
    for h in _ime_targets(widget):
        set_ime_enabled(h, enabled)


def _ime_targets(widget: tkinter.Misc) -> list[int]:
    """Collect the HWNDs that own `widget`: widget, toplevel, real toplevel, focused."""
    hwnds: list[int] = []
    try:
        for h in (widget.winfo_id(), widget.winfo_toplevel().winfo_id(), toplevel_hwnd(widget)):
            if h and h not in hwnds:
                hwnds.append(h)
        if is_app_foreground():
            fh = user32.GetFocus()
            if fh and fh not in hwnds:
                hwnds.append(fh)
    except Exception:
        pass
    return hwnds


# ═══════════════════════ Windows DPAPI ═══════════════════════
_CRYPTPROTECT_UI_FORBIDDEN = 0x01
_DPAPI_PREFIX = "dpapi:"
_DPAPI_DESCRIPTION = "SecurePassGen"


def _data_blob(raw: bytes) -> tuple[DATA_BLOB, ctypes.Array]:
    """Build an input DATA_BLOB over `raw`; keep the returned buffer alive during the call."""
    buf = ctypes.create_string_buffer(raw, len(raw))
    return DATA_BLOB(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_byte))), buf


def _blob_bytes(blob: DATA_BLOB) -> bytes:
    """Copy a DPAPI output blob out and free the local allocation."""
    try:
        return ctypes.string_at(blob.pbData, blob.cbData)
    finally:
        kernel32.LocalFree(blob.pbData)


def dpapi_protect(plaintext: str) -> str:
    """Encrypt a string with the current Windows user's DPAPI credentials."""
    if not plaintext:
        return ""
    if not IS_WINDOWS:
        return ""
    in_blob, buf = _data_blob(plaintext.encode("utf-8"))
    out_blob = DATA_BLOB()
    if not crypt32.CryptProtectData(ctypes.byref(in_blob), _DPAPI_DESCRIPTION, None, None, None,
                                    _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out_blob)):
        raise ctypes.WinError(ctypes.get_last_error())
    return _DPAPI_PREFIX + base64.b64encode(_blob_bytes(out_blob)).decode("ascii")


def dpapi_unprotect(token: str) -> str:
    """Decrypt a DPAPI token created by `dpapi_protect`."""
    if not token or not token.startswith(_DPAPI_PREFIX) or not IS_WINDOWS:
        return ""
    try:
        raw = base64.b64decode(token[len(_DPAPI_PREFIX):].encode("ascii"))
    except Exception:
        return ""
    in_blob, buf = _data_blob(raw)
    out_blob = DATA_BLOB()
    if not crypt32.CryptUnprotectData(ctypes.byref(in_blob), None, None, None, None,
                                      _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out_blob)):
        return ""
    try:
        return _blob_bytes(out_blob).decode("utf-8")
    except UnicodeDecodeError:
        return ""


# ═══════════════════════ Child-window glass ═══════════════════════
GWL_STYLE = -16
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_APPWINDOW = 0x00040000
WS_EX_TOOLWINDOW = 0x00000080
WS_MINIMIZEBOX = 0x00020000
WS_SYSMENU = 0x00080000
WS_CAPTION = 0x00C00000
WS_THICKFRAME = 0x00040000
LWA_COLORKEY = 0x01
LWA_ALPHA = 0x02
GLASS_COLORKEY_HEX = "#010203"
GLASS_COLORKEY_REF = 0x00030201  # COLORREF 0x00BBGGRR for #010203
GLASS_COLORKEY_LIGHT_HEX = "#FAFBFD"
GLASS_COLORKEY_LIGHT_REF = 0x00FDFBFA  # COLORREF 0x00BBGGRR for #FAFBFD

_GLASS_STATE: dict[int, tuple[bool, int, int]] = {}


def glass_colorkey(dark: bool = True) -> tuple[str, int]:
    """Return theme-appropriate colorkey (hex, COLORREF) to avoid light-mode dark flashes."""
    if dark:
        return GLASS_COLORKEY_HEX, GLASS_COLORKEY_REF
    return GLASS_COLORKEY_LIGHT_HEX, GLASS_COLORKEY_LIGHT_REF


def set_child_glass(hwnd: int, alpha: int, enabled: bool = True,
                    colorkey_ref: int = GLASS_COLORKEY_REF) -> None:
    """Apply hardware-composited translucency + rounded-corner colorkey to a child HWND."""
    if not IS_WINDOWS or not hwnd:
        return
    a = max(0, min(255, int(alpha)))
    state = (bool(enabled), a, int(colorkey_ref))
    if _GLASS_STATE.get(hwnd) == state:
        return
    with _best_effort():
        _apply_child_glass(hwnd, state)


def _apply_child_glass(hwnd: int, state: tuple[bool, int, int]) -> None:
    """Set or clear WS_EX_LAYERED plus colorkey/alpha, tracking the last applied state."""
    enabled, a, colorkey_ref = state
    ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    if enabled:
        if not (ex & WS_EX_LAYERED):
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex | WS_EX_LAYERED)
        user32.SetLayeredWindowAttributes(
            hwnd,
            colorkey_ref,
            a,
            LWA_COLORKEY | LWA_ALPHA,
        )
        _GLASS_STATE[hwnd] = state
    else:
        if ex & WS_EX_LAYERED:
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex & ~WS_EX_LAYERED)
        _GLASS_STATE.pop(hwnd, None)


# ═══════════════════════ Window state & geometry ═══════════════════════
SW_HIDE = 0
SW_SHOW = 5
SW_MINIMIZE = 6
SW_RESTORE = 9
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
WM_NCLBUTTONDOWN = 0x00A1
HTCAPTION = 2
HWND_TOPMOST = wintypes.HWND(-1)
HWND_NOTOPMOST = wintypes.HWND(-2)


def hide_window(hwnd: int) -> None:
    """Hide a top-level window via Win32 SW_HIDE without unmapping Tk child widgets."""
    if IS_WINDOWS and hwnd:
        with _best_effort():
            user32.ShowWindow(hwnd, SW_HIDE)


def show_window(hwnd: int) -> None:
    """Show a hidden/minimized top-level window via Win32 ShowWindow."""
    if IS_WINDOWS and hwnd:
        with _best_effort():
            user32.ShowWindow(hwnd, SW_RESTORE if user32.IsIconic(hwnd) else SW_SHOW)


def minimize_window(hwnd: int) -> None:
    """Minimize a window to the taskbar."""
    if IS_WINDOWS and hwnd:
        with _best_effort():
            user32.ShowWindow(hwnd, SW_MINIMIZE)


def is_iconic(hwnd: int) -> bool:
    """Return True if the HWND is currently minimized."""
    if not IS_WINDOWS or not hwnd:
        return False
    with _best_effort():
        return bool(user32.IsIconic(hwnd))
    return False


def apply_borderless_window(hwnd: int) -> None:
    """Keep borderless window on the Windows taskbar, allow minimize, and request Win11 rounded corners."""
    if not IS_WINDOWS or not hwnd:
        return
    with _best_effort():
        _apply_borderless_style(hwnd)
    _request_rounded_corners(hwnd)


def _apply_borderless_style(hwnd: int) -> None:
    """Drop caption/resize borders but keep a taskbar button and a minimize box."""
    ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    new_ex = (ex & ~WS_EX_TOOLWINDOW) | WS_EX_APPWINDOW
    st = user32.GetWindowLongW(hwnd, GWL_STYLE)
    new_st = (st & ~(WS_CAPTION | WS_THICKFRAME)) | WS_MINIMIZEBOX | WS_SYSMENU
    changed = False
    if new_ex != ex:
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_ex)
        changed = True
    if new_st != st:
        user32.SetWindowLongW(hwnd, GWL_STYLE, new_st)
        changed = True
    if changed:
        user32.SetWindowPos(
            hwnd,
            None,
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
        )


def _request_rounded_corners(hwnd: int) -> None:
    """Ask DWM for Win11 rounded corners; no-op when dwmapi is unavailable."""
    if _dwmapi is None:
        return
    with _best_effort():
        pref = ctypes.c_int(2)  # DWMWCP_ROUND
        _dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))


def bring_to_front(hwnd: int) -> None:
    """Raise a window and hand it keyboard focus, working around Windows foreground rules."""
    if not IS_WINDOWS or not hwnd:
        return
    user32.ShowWindow(hwnd, SW_RESTORE if user32.IsIconic(hwnd) else SW_SHOW)
    fg = user32.GetForegroundWindow()
    if fg == hwnd:
        return
    fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    my_tid = kernel32.GetCurrentThreadId()
    attached = bool(fg_tid and fg_tid != my_tid and user32.AttachThreadInput(my_tid, fg_tid, True))
    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(my_tid, fg_tid, False)


def get_cursor_pos() -> tuple[int, int] | None:
    """Return current screen cursor position in physical pixels."""
    if not IS_WINDOWS:
        return None
    pt = wintypes.POINT()
    with _best_effort():
        if user32.GetCursorPos(ctypes.byref(pt)):
            return int(pt.x), int(pt.y)
    return None


def get_window_pos(hwnd: int) -> tuple[int, int] | None:
    """Return top-left corner of `hwnd` in physical screen pixels."""
    if not IS_WINDOWS or not hwnd:
        return None
    rc = wintypes.RECT()
    with _best_effort():
        if user32.GetWindowRect(hwnd, ctypes.byref(rc)):
            return int(rc.left), int(rc.top)
    return None


def move_window(hwnd: int, x: int, y: int) -> None:
    """Move a window smoothly without resizing or entering a modal OS drag loop."""
    if IS_WINDOWS and hwnd:
        with _best_effort():
            user32.SetWindowPos(
                hwnd,
                None,
                int(x),
                int(y),
                0,
                0,
                SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE,
            )


def start_window_drag(hwnd: int) -> None:
    """Deprecated no-op kept for compatibility; use non-modal move_window drag controller."""
    _ = hwnd


# ═══════════════════════ Capture protection & redraw ═══════════════════════
WDA_NONE = 0x00000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011
WM_SETREDRAW = 0x000B
RDW_INVALIDATE = 0x0001
RDW_ERASE = 0x0004
RDW_ALLCHILDREN = 0x0080
RDW_UPDATENOW = 0x0100


def set_capture_protection(hwnd: int, enabled: bool) -> bool:
    """Exclude window from screenshots & screen recordings (Windows 10 2004+ / 11)."""
    if not IS_WINDOWS or not hwnd:
        return False
    with _best_effort():
        return bool(user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE if enabled else WDA_NONE))
    return False


def freeze_redraw(hwnd: int, freeze: bool) -> None:
    """Pause or resume repainting on a toplevel window without erasing background to gray."""
    if not IS_WINDOWS or not hwnd:
        return
    with _best_effort():
        user32.SendMessageW(hwnd, WM_SETREDRAW, 0 if freeze else 1, 0)
        if not freeze:
            user32.RedrawWindow(
                hwnd, None, None,
                RDW_INVALIDATE | RDW_ALLCHILDREN | RDW_UPDATENOW,
            )
