"""Точка входа: pythonw run.pyw (без консоли) или python run.pyw."""
from __future__ import annotations

import sys
import tkinter as tk
from pathlib import Path
from tkinter import messagebox

from app.controller import Controller
from app.store import Store
from common import winapi
from engine import tunhost
from gui.kit.texts import T
from gui.window import MainWindow

_ASSETS = Path(__file__).resolve().parent / "assets"


def _main() -> None:
    if tunhost.HELPER_FLAG in sys.argv:  # посредник sing-box с правами администратора, без окна
        tunhost.main(sys.argv)
        return
    winapi.dpi_aware()
    if tk.TkVersion < 9.0:
        messagebox.showerror(T.app.name, T.app.need_tk.format(version=tk.TkVersion))
        sys.exit(1)
    if not winapi.acquire_single_instance("XrayHub"):
        messagebox.showinfo(T.app.name, T.app.running)
        sys.exit(0)

    store = Store()
    try:
        store.load()
    except (OSError, ValueError, TypeError) as e:
        messagebox.showerror(T.app.name, T.app.state_unreadable.format(path=store.path, error=e))
    if store.backup:
        messagebox.showinfo(T.app.name, T.app.state_reset.format(path=store.path, backup=store.backup))
    ctrl = Controller(store)
    win = MainWindow(ctrl)
    try:
        if winapi.IS_WINDOWS:
            win.iconbitmap(str(_ASSETS / "xrayhub.ico"))
        else:
            win.iconphoto(True, tk.PhotoImage(file=str(_ASSETS / "xrayhub.png")))
    except tk.TclError:
        pass
    try:
        menu = [(T.tray.show, "show"), (T.tray.start_all, "start_all"), (T.tray.stop_all, "stop_all"), None,
                (T.tray.exit, "exit")]
        win.attach_tray(winapi.Tray(T.app.name, menu, lambda a: ctrl.emit("tray", a), str(_ASSETS / "xrayhub.ico")))
    except OSError:
        pass  # без трея крестик завершает приложение
    if "--minimized" in sys.argv and win.tray:
        win.withdraw()
    try:
        win.mainloop()
    finally:
        ctrl.shutdown()


if __name__ == "__main__":
    _main()
