"""Страница «Настройки»."""
from __future__ import annotations

import tkinter as tk
from dataclasses import replace
from tkinter import filedialog, ttk
from typing import TYPE_CHECKING

from app.models import Settings
from gui.kit.texts import T
from gui.kit.widgets import Form, px

if TYPE_CHECKING:
    from gui.window import MainWindow

_LOGLEVELS = ["debug", "info", "warning", "error", "none"]


class SettingsPage(ttk.Frame):
    def __init__(self, master, win: "MainWindow") -> None:
        super().__init__(master)
        self._win = win
        self._build(win.ctrl.store.settings)

    def _build(self, s: Settings) -> None:
        form = Form(self, wrap=px(560))
        form.pack(fill="x", anchor="n")

        path = ttk.Frame(form)
        self._xray_entry = ttk.Entry(path)
        self._xray_entry.insert(0, s.xray_path)
        self._xray_entry.pack(side="left", fill="x", expand=True)
        ttk.Button(path, text=T.settings.browse, command=self._on_browse).pack(side="left", padx=px(6, 0))
        form.field(T.settings.xray, path, T.settings.xray_hint)

        self._port_entry = form.field(T.settings.first_port, ttk.Entry(form, width=8), T.settings.first_port_hint,
                                      stretch=False)
        self._port_entry.insert(0, str(s.first_port))
        self._url_entry = form.field(T.settings.probe_url, ttk.Entry(form), T.settings.probe_url_hint)
        self._url_entry.insert(0, s.probe_url)
        self._level_var = tk.StringVar(value=s.loglevel)
        form.field(T.settings.loglevel, ttk.Combobox(form, values=_LOGLEVELS, textvariable=self._level_var,
                                                     state="readonly", width=10), stretch=False)
        self._lan_var = tk.BooleanVar(value=s.listen_lan)
        form.put(ttk.Checkbutton(form, text=T.settings.lan, variable=self._lan_var), pady=px(10, 0))
        form.put(ttk.Label(form, text=T.settings.lan_hint, wraplength=px(640)))
        self._tray_var = tk.BooleanVar(value=s.close_to_tray)
        form.put(ttk.Checkbutton(form, text=T.settings.tray, variable=self._tray_var), pady=px(10, 0))
        form.put(ttk.Label(form, text=T.settings.tray_hint, wraplength=px(640)))
        form.put(ttk.Button(form, text=T.settings.save, command=self._on_save), pady=px(14, 0))

    # --- обработчики ---

    def _on_browse(self) -> None:
        path = filedialog.askopenfilename(parent=self, title="xray.exe",
                                          filetypes=[("xray", "xray.exe xray"), (T.settings.all_files, "*")])
        if path:
            self._xray_entry.delete(0, "end")
            self._xray_entry.insert(0, path)

    def _on_save(self) -> None:
        try:
            first_port = int(self._port_entry.get())
        except ValueError:
            self._win.message(T.settings.first_port_error)
            return
        ctrl = self._win.ctrl
        old = ctrl.store.settings
        ctrl.update_settings(replace(
            old, xray_path=self._xray_entry.get().strip(), listen_lan=self._lan_var.get(),
            loglevel=self._level_var.get(), probe_url=self._url_entry.get().strip() or old.probe_url,
            first_port=first_port, close_to_tray=self._tray_var.get()))
        ok, msg = self._win.check_xray()
        self._win.message(T.settings.saved.format(version=msg) if ok else msg)
