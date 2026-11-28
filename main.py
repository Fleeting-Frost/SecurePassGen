"""SecurePassGen — application entrypoint."""

import os
import sys

# Ensure project root is importable when invoked from any working directory
_ROOT = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from spg import APP_NAME  # noqa: E402
from spg.platform import win32  # noqa: E402


def main() -> int:
    win32.set_app_user_model_id("SecurePassGen.Desktop.App")
    instance = win32.SingleInstance(APP_NAME)
    if instance.already_running:
        instance.activate_existing()
        instance.close()
        return 0

    from spg.ui.app import App

    start_hidden = "--minimized" in sys.argv
    app = App(instance, start_hidden=start_hidden)
    try:
        app.mainloop()
    finally:
        instance.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
