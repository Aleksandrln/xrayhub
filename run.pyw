"""Точка входа: pythonw run.pyw (без консоли) или python run.pyw."""
from __future__ import annotations

import sys
from pathlib import Path

from app.controller import Controller
from app.store import Store
from common import winapi
from engine import tunhost
from gui.kit.texts import T

_ASSETS = Path(__file__).resolve().parent / "assets"


def _main() -> None:
    if tunhost.HELPER_FLAG in sys.argv:  # посредник sing-box с правами администратора, без окна
        tunhost.main(sys.argv)
        return
    try:
        from gui.window import MainWindow
    except ImportError:
        winapi.message_box(T.app.name, T.app.need_slint, error=True)
        sys.exit(1)
    if not winapi.acquire_single_instance("XrayHub"):
        winapi.message_box(T.app.name, T.app.running)
        sys.exit(0)

    store = Store()
    try:
        store.load()
    except (OSError, ValueError, TypeError) as e:
        winapi.message_box(T.app.name, T.app.state_unreadable.format(path=store.path, error=e), error=True)
    if store.backup:
        winapi.message_box(T.app.name, T.app.state_reset.format(path=store.path, backup=store.backup))
    ctrl = Controller(store)
    win = MainWindow(ctrl)
    try:
        menu = [(T.tray.show, "show"), (T.tray.start_all, "start_all"), (T.tray.stop_all, "stop_all"), None,
                (T.tray.exit, "exit")]
        win.attach_tray(winapi.Tray(T.app.name, menu, lambda a: ctrl.emit("tray", a), str(_ASSETS / "xrayhub.ico")))
    except OSError:
        pass  # без трея крестик завершает приложение
    if not ("--minimized" in sys.argv and win.tray):
        win.show()
    try:
        win.run()
    finally:
        ctrl.shutdown()


if __name__ == "__main__":
    _main()
