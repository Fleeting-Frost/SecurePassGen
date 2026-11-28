"""Debug mode audit & crash-source logger (operations, generation traces, faulthandler & exceptions)."""

from __future__ import annotations

import faulthandler
import os
import platform
import sys
import threading
import time
import traceback
from typing import TextIO

MAX_LOG_BYTES = 5 * 1024 * 1024  # 5 MB rotation threshold
LOG_BACKUP_SUFFIX = ".1"
MAX_VALUE_CHARS = 240
BANNER_WIDTH = 72

_LOCK = threading.RLock()
_ENABLED = False
_LOG_PATH: str | None = None
_FH: TextIO | None = None
_ORIG_SYS_HOOK = sys.excepthook
_ORIG_THREAD_HOOK = getattr(threading, "excepthook", None)
_HOOKS_INSTALLED = False


def is_enabled() -> bool:
    """Whether debug mode logging is currently active."""
    return _ENABLED


def current_log_path() -> str | None:
    """Path of the log file currently in use, if any."""
    return _LOG_PATH


def _ts() -> str:
    now = time.time()
    ms = int((now - int(now)) * 1000)
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)) + f".{ms:03d}"


def _format_value(v) -> str:
    if isinstance(v, float):
        return f"{v:.2f}"
    s = repr(v) if isinstance(v, (dict, list, tuple, set)) else str(v)
    s = s.replace("\r", "\\r").replace("\n", "\\n")
    if len(s) > MAX_VALUE_CHARS:
        s = s[:MAX_VALUE_CHARS - 3] + "..."
    return s


def _rotate_if_needed(path: str) -> None:
    try:
        if os.path.exists(path) and os.path.getsize(path) >= MAX_LOG_BYTES:
            bak = path + LOG_BACKUP_SUFFIX
            try:
                if os.path.exists(bak):
                    os.remove(bak)
            except OSError:
                pass
            os.replace(path, bak)
    except OSError:
        pass


def _write_raw(text: str) -> None:
    global _FH
    if not _ENABLED or _FH is None:
        return
    try:
        _FH.write(text)
        _FH.flush()
    except Exception:
        pass


def _sys_excepthook(exc_type, exc_value, exc_tb):
    log_exception("sys.excepthook", (exc_type, exc_value, exc_tb))
    if _ORIG_SYS_HOOK is not None:
        _ORIG_SYS_HOOK(exc_type, exc_value, exc_tb)


def _thread_excepthook(args):
    name = getattr(args.thread, "name", "unknown") if getattr(args, "thread", None) else "unknown"
    log_exception(f"threading.excepthook(thread={name})", (args.exc_type, args.exc_value, args.exc_traceback))
    if _ORIG_THREAD_HOOK is not None:
        _ORIG_THREAD_HOOK(args)


def _enable_faulthandler() -> None:
    """Route interpreter-level crash dumps into the debug log."""
    try:
        faulthandler.enable(file=_FH, all_threads=True)
    except Exception:
        pass


def _disable_faulthandler() -> None:
    """Stop routing interpreter-level crash dumps into the debug log."""
    try:
        if faulthandler.is_enabled():
            faulthandler.disable()
    except Exception:
        pass


def _close_handle() -> None:
    """Flush, close and forget the active log file handle."""
    global _FH
    if _FH is None:
        return
    _disable_faulthandler()
    try:
        _FH.flush()
        _FH.close()
    except Exception:
        pass
    _FH = None


def _install_hooks() -> None:
    """Install the process-wide and per-thread exception hooks."""
    global _HOOKS_INSTALLED
    if _HOOKS_INSTALLED:
        return
    sys.excepthook = _sys_excepthook
    if hasattr(threading, "excepthook"):
        threading.excepthook = _thread_excepthook
    _HOOKS_INSTALLED = True


def _remove_hooks() -> None:
    """Restore the exception hooks that were active before debug mode started."""
    global _HOOKS_INSTALLED
    if not _HOOKS_INSTALLED:
        return
    sys.excepthook = _ORIG_SYS_HOOK
    if _ORIG_THREAD_HOOK is not None and hasattr(threading, "excepthook"):
        threading.excepthook = _ORIG_THREAD_HOOK
    _HOOKS_INSTALLED = False


def _disable_logging() -> None:
    """Write the shutdown marker, then release the handle and crash hooks."""
    global _ENABLED
    if _ENABLED:
        _write_raw(f"[{_ts()}] [MAIN] [DEBUG] debug_mode_disabled\n")
    _ENABLED = False
    _disable_faulthandler()
    _close_handle()
    _remove_hooks()


def _enable_logging() -> None:
    """Open the log file, install crash hooks and write the startup banner."""
    global _LOG_PATH, _FH, _ENABLED
    if not _LOG_PATH:
        from . import paths
        _LOG_PATH = paths.debug_log_file()

    # Already enabled on the exact same path
    if _ENABLED and _FH is not None and not _FH.closed:
        return

    os.makedirs(os.path.dirname(_LOG_PATH) or ".", exist_ok=True)
    _rotate_if_needed(_LOG_PATH)
    _close_handle()
    _FH = open(_LOG_PATH, "a", encoding="utf-8", buffering=1)
    _ENABLED = True
    _enable_faulthandler()
    _install_hooks()
    _write_raw(
        f"\n{'=' * BANNER_WIDTH}\n"
        f"[{_ts()}] [MAIN] [DEBUG] debug_mode_enabled | pid={os.getpid()} "
        f"python={sys.version.split()[0]} platform={platform.platform()} "
        f"frozen={bool(getattr(sys, 'frozen', False))}\n"
    )


def configure(enabled: bool, log_path: str | None = None) -> None:
    """Enable or disable debug mode logging and crash hooks."""
    global _LOG_PATH
    with _LOCK:
        if log_path:
            _LOG_PATH = log_path
        if enabled:
            _enable_logging()
        else:
            _disable_logging()


def _format_event(tname: str, category: str, action: str, fields: dict) -> str:
    """Render one log line, appending ``key=value`` pairs when present."""
    kv = " ".join(f"{k}={_format_value(v)}" for k, v in fields.items())
    suffix = f" | {kv}" if kv else ""
    return f"[{_ts()}] [{tname}] [{category}] {action}{suffix}\n"


def log(category: str, action: str, /, **fields) -> None:
    """Record a single timestamped event when debug mode is active."""
    if not _ENABLED:
        return
    line = _format_event(threading.current_thread().name, category, action, fields)
    with _LOCK:
        _write_raw(line)


def log_exception(context: str, exc_info=None) -> None:
    """Record a full traceback for an exception."""
    if not _ENABLED:
        return
    if exc_info is None:
        exc_info = sys.exc_info()
    tb_txt = "".join(traceback.format_exception(*exc_info)) if exc_info and exc_info[0] is not None else "(no active exc)\n"
    block = f"[{_ts()}] [{threading.current_thread().name}] [CRASH] exception in {context}\n{tb_txt}"
    with _LOCK:
        _write_raw(block)


def clear_log(log_path: str | None = None) -> None:
    """Truncate the debug log file safely."""
    global _FH
    with _LOCK:
        target = log_path or _LOG_PATH
        if not target:
            from . import paths
            target = paths.debug_log_file()
        was_enabled = _ENABLED
        _close_handle()
        try:
            with open(target, "w", encoding="utf-8") as f:
                f.write("")
        except OSError:
            pass
        if was_enabled:
            _FH = open(target, "a", encoding="utf-8", buffering=1)
            _enable_faulthandler()
            _write_raw(f"[{_ts()}] [MAIN] [DEBUG] log_cleared\n")


def shutdown() -> None:
    """Flush and close the debug log cleanly on normal app exit."""
    global _ENABLED
    with _LOCK:
        if _ENABLED:
            _write_raw(f"[{_ts()}] [MAIN] [APP] clean_shutdown\n")
        _ENABLED = False
        _disable_faulthandler()
        _close_handle()
