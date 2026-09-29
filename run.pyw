"""Точка входа: pythonw run.pyw (без консоли) или python run.pyw."""
from __future__ import annotations

import sys
import tkinter as tk
from pathlib import Path
from tkinter import messagebox

import customtkinter as ctk

from app import Controller
from common import winapi
from gui.window import MainWindow
from store import Store

_ASSETS = Path(__file__).resolve().parent / "assets"


def _main() -> None:
    if not winapi.acquire_single_instance("XrayHub"):
        root = tk.Tk()
        root.withdraw()
        messagebox.showinfo("XrayHub", "XrayHub уже запущен — значок в трее.")
        sys.exit(0)

    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("blue")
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
