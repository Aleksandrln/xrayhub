"""Владелец страницы «Настройки» (макет gui/layout/settings.py): черновик из store.settings, сохранение."""
from __future__ import annotations

from dataclasses import dataclass, replace
from tkinter import filedialog
from typing import TYPE_CHECKING

from gui.kit.texts import T

if TYPE_CHECKING:
    from .window import MainWindow


@dataclass
class _SettingsDraft:
    xray_path: str
    listen_lan: bool
    first_port: str
    probe_url: str
    loglevel: str
    close_to_tray: bool


class SettingsPage:
    def __init__(self, win: MainWindow) -> None:
        self._win = win

    def new_draft(self) -> _SettingsDraft:
        s = self._win.ctrl.store.settings
        return _SettingsDraft(s.xray_path, s.listen_lan, str(s.first_port), s.probe_url, s.loglevel, s.close_to_tray)

    def on_browse(self) -> None:
        path = filedialog.askopenfilename(parent=self.manager.root, title="xray.exe",
                                          filetypes=[("xray", "xray.exe xray"), (T.settings.all_files, "*")])
        if path:
            self.ui.xray_path = path

    def on_save(self) -> None:
        d = self.ui
        try:
            first_port = int(d.first_port)
        except ValueError:
            self._win.toast(T.settings.first_port_error)
            return
        ctrl = self._win.ctrl
        old = ctrl.store.settings
        ctrl.update_settings(replace(
            old, xray_path=d.xray_path.strip(), listen_lan=d.listen_lan, loglevel=d.loglevel,
            probe_url=d.probe_url.strip() or old.probe_url, first_port=first_port, close_to_tray=d.close_to_tray))
        ok, msg = self._win.check_xray()
        self._win.toast(T.settings.saved.format(version=msg) if ok else msg, "ok" if ok else "error")
