"""Страница «Настройки»."""
from __future__ import annotations

import tkinter as tk
from dataclasses import replace
from tkinter import filedialog
from typing import TYPE_CHECKING

from app.models import Settings
from gui.kit.texts import T
from gui.kit.theme import BG, CARD, GREEN, RED, px
from gui.kit.widgets import Form, button, combo, entry, frame, header, switch

if TYPE_CHECKING:
    from gui.window import MainWindow

_LOGLEVELS = ["debug", "info", "warning", "error", "none"]


class SettingsPage(tk.Frame):
    def __init__(self, master, win: "MainWindow") -> None:
        super().__init__(master, bg=BG)
        self._win = win
        self._build(win.ctrl.store.settings)

    def _build(self, s: Settings) -> None:
        header(self, T.settings.title).pack(fill="x", padx=px(18), pady=px(16, 10))
        form = Form(self, inline=True, bg=CARD)
        form.pack(fill="x", padx=px(18))

        path = frame(form)
        self._xray_entry = entry(path, s.xray_path, 9)
        self._xray_entry.pack(side="left", fill="x", expand=True)
        button(path, T.settings.browse, self._on_browse).pack(side="left", padx=px(6, 0))
        form.field(T.settings.xray, path, T.settings.xray_hint)

        self._lan_var = tk.BooleanVar(value=s.listen_lan)
        form.field(T.settings.lan, switch(form, self._lan_var), T.settings.lan_hint, stretch=False)
        self._port_entry = form.field(T.settings.first_port, entry(form, str(s.first_port), width=8),
                                      T.settings.first_port_hint, stretch=False)
        self._url_entry = form.field(T.settings.probe_url, entry(form, s.probe_url, 9), T.settings.probe_url_hint)
        self._level_var = tk.StringVar(value=s.loglevel)
        form.field(T.settings.loglevel, combo(form, _LOGLEVELS, self._level_var, width=9), stretch=False)
        self._tray_var = tk.BooleanVar(value=s.close_to_tray)
        form.field(T.settings.tray, switch(form, self._tray_var), T.settings.tray_hint, stretch=False)

        button(self, T.settings.save, self._on_save, "accent").pack(anchor="e", padx=px(18), pady=px(12))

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
            self._win.toast(T.settings.first_port_error)
            return
        ctrl = self._win.ctrl
        old = ctrl.store.settings
        ctrl.update_settings(replace(
            old, xray_path=self._xray_entry.get().strip(), listen_lan=self._lan_var.get(),
            loglevel=self._level_var.get(), probe_url=self._url_entry.get().strip() or old.probe_url,
            first_port=first_port, close_to_tray=self._tray_var.get()))
        ok, msg = self._win.check_xray()
        self._win.toast(T.settings.saved.format(version=msg) if ok else msg, GREEN if ok else RED)
