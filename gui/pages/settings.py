"""Страница «Настройки»."""
from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import slint

from common import texts, winapi
from common.texts import T
from gui.kit.theme import GREEN, RED

if TYPE_CHECKING:
    from gui.window import MainWindow


def _port_number(text: str) -> int:
    """Номер порта 1–65535 или 0."""
    text = text.strip()
    return int(text) if text.isdigit() and 1 <= int(text) <= 65535 else 0


class SettingsPage:
    def __init__(self, win: "MainWindow") -> None:
        self._win = win
        win.ui.Prefs.can_browse = winapi.IS_WINDOWS
        self._langs = ["", *texts.LANGS]  # пункты списка «Язык»: '' — как в ОС
        system = texts.LANGS[texts.resolve("")]
        win.ui.Prefs.languages = slint.ListModel([T.settings.language_system.format(name=system),
                                                  *texts.LANGS.values()])
        self._show()
        win.bind(win.ui.Prefs, browse_xray=self._on_browse_xray, browse_singbox=self._on_browse_singbox,
                 save=self._on_save, backup_save=self._on_backup_save, backup_load=self._on_backup_load)

    def _show(self) -> None:
        """Поля формы — из настроек."""
        p, s = self._win.ui.Prefs, self._win.ctrl.store.settings
        p.xray, p.singbox, p.clash_port = s.xray_path, s.singbox_path, str(s.clash_api_port)
        p.lan, p.first_port, p.probe_url = s.listen_lan, str(s.first_port), s.probe_url
        p.loglevel, p.tray, p.reconnect = s.loglevel, s.close_to_tray, s.reconnect
        p.language = self._langs.index(s.language) if s.language in self._langs else 0

    # --- обработчики ---

    def _on_browse_xray(self) -> None:
        self._win.pick_file("xray.exe", [("xray", "xray.exe"), (T.settings.all_files, "*.*")], self._on_pick_xray)

    def _on_pick_xray(self, path: str) -> None:
        self._win.ui.Prefs.xray = path

    def _on_browse_singbox(self) -> None:
        self._win.pick_file("sing-box.exe", [("sing-box", "sing-box.exe"), (T.settings.all_files, "*.*")],
                            self._on_pick_singbox)

    def _on_pick_singbox(self, path: str) -> None:
        self._win.ui.Prefs.singbox = path

    def _on_save(self) -> None:
        p, win = self._win.ui.Prefs, self._win
        first_port, clash_port = _port_number(p.first_port), _port_number(p.clash_port)
        if not first_port:
            win.toast(T.settings.first_port_error)
            return
        if not clash_port:
            win.toast(T.settings.clash_port_error)
            return
        ctrl = win.ctrl
        old = ctrl.store.settings
        ctrl.update_settings(replace(
            old, xray_path=p.xray.strip(), listen_lan=p.lan, loglevel=p.loglevel,
            probe_url=p.probe_url.strip() or old.probe_url, first_port=first_port, close_to_tray=p.tray,
            singbox_path=p.singbox.strip(), clash_api_port=clash_port, reconnect=p.reconnect,
            language=self._langs[p.language] if 0 <= p.language < len(self._langs) else old.language))
        win.background(ctrl.xray_ok, self._on_checked)

    def _on_backup_save(self) -> None:
        self._win.dialogs.backup(False, self._on_restored)

    def _on_backup_load(self) -> None:
        self._win.dialogs.backup(True, self._on_restored)

    def _on_restored(self) -> None:
        """Архив загружен: настройки могли смениться."""
        self._show()

    def _on_checked(self, result: tuple[bool, str]) -> None:
        """Итог `xray version` (пул окна): настройки уже применены, тост — версия или что не так."""
        ok, msg = result
        self._win.toast(T.settings.saved.format(version=msg) if ok else msg, GREEN if ok else RED)
