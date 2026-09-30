"""Точка входа: pythonw run.pyw (без консоли) или python run.pyw."""
from __future__ import annotations

import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox

from app.controller import Controller
from app.store import Store
from common import winapi
from gui.kit.texts import T
from gui.window import MainWindow

_ASSETS = Path(__file__).resolve().parent / "assets"


def _tray(ctrl: Controller):
    """Значок в трее (pystray, свой поток). Пункт по умолчанию — клик по значку."""
    import pystray
    from PIL import Image

    def item(text: str, action: str, default: bool = False) -> pystray.MenuItem:
        return pystray.MenuItem(text, lambda: ctrl.emit("tray", action), default=default)

    icon = pystray.Icon(T.app.name, Image.open(_ASSETS / "xrayhub.ico"), T.app.name, pystray.Menu(
        item(T.tray.show, "show", default=True), item(T.tray.start_all, "start_all"),
        item(T.tray.stop_all, "stop_all"), pystray.Menu.SEPARATOR, item(T.tray.exit, "exit")))
    threading.Thread(target=icon.run, name="tray", daemon=True).start()
    return icon


def _main() -> None:
    winapi.dpi_aware()
    if not winapi.acquire_single_instance("XrayHub"):
        messagebox.showinfo(T.app.name, T.app.running)
        sys.exit(0)

    store = Store()
    try:
        store.load()
    except (OSError, ValueError, TypeError) as e:
        messagebox.showerror(T.app.name, T.app.state_unreadable.format(path=store.path, error=e))
    ctrl = Controller(store)
    win = MainWindow(ctrl)
    try:
        if winapi.IS_WINDOWS:
            win.iconbitmap(str(_ASSETS / "xrayhub.ico"))
        else:
            win.iconphoto(True, tk.PhotoImage(file=str(_ASSETS / "xrayhub.png")))
    except tk.TclError:
        pass
    if winapi.IS_WINDOWS:  # без трея крестик завершает приложение
        win.attach_tray(_tray(ctrl))
    if "--minimized" in sys.argv and win.tray:
        win.withdraw()
    try:
        win.mainloop()
    finally:
        ctrl.shutdown()


if __name__ == "__main__":
    _main()
