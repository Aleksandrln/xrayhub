"""Точка входа: pythonw run.pyw (без консоли) или python run.pyw."""
from __future__ import annotations

import sys
import tkinter as tk
from pathlib import Path
from tkinter import messagebox

from app import Controller
from common import winapi
from gui.window import MainWindow
from store import Store

_ASSETS = Path(__file__).resolve().parent / "assets"


def _main() -> None:
    winapi.dpi_aware()
    if tk.TkVersion < 9.0:
        messagebox.showerror("XrayHub", f"Нужен Tk 9 (Python 3.14.7+ с python.org), сейчас Tk {tk.TkVersion}.")
        sys.exit(1)
    if not winapi.acquire_single_instance("XrayHub"):
        messagebox.showinfo("XrayHub", "XrayHub уже запущен — значок в трее.")
        sys.exit(0)

    store = Store()
    try:
        store.load()
    except (OSError, ValueError, TypeError) as e:
        messagebox.showerror("XrayHub", f"Не удалось прочитать {store.path}:\n{e}\nБудет создано новое состояние.")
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
        win.attach_tray(winapi.Tray("XrayHub", lambda a: ctrl.emit("tray", a), str(_ASSETS / "xrayhub.ico")))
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
