"""Страница «Настройки»."""
from __future__ import annotations

import re
import secrets
from dataclasses import replace
from typing import TYPE_CHECKING

import slint

from app.state.models import Settings
from common import autostart, loopback, texts, winapi
from common.texts import T
from engine import exes
from engine.xray.probe import UrlCheck
from gui.kit.theme import GREEN, GREY, RED, YELLOW
from gui.kit.ui import Rows
from gui.present import group_title

if TYPE_CHECKING:
    from gui.window import MainWindow


_CHECK_GROUPS = 2  # «Проверить» URL пробы: через сколько работающих групп
# Логин и пароль портов — печатные ASCII без пробелов, в логине нет «:» (разделитель в HTTP); длина — предел SOCKS5.
_LOGIN = re.compile(r"[!-9;-~]{1,255}")
_PASSWORD = re.compile(r"[!-~]{1,255}")


def _check_line(label: str, r: UrlCheck) -> dict:
    result = T.settings.check_ok.format(ms=T.units.ms.format(n=r.ms), code=r.code) if r.ms is not None \
        else T.settings.check_code.format(code=r.code) if r.code else T.settings.check_error.format(error=r.error)
    return {"text": T.settings.check_line.format(label=label, result=result), "tone": GREEN if r.ms is not None else RED}


def _exe_filter(name: str) -> tuple[str, list[tuple[str, str]]]:
    """Имя файла и фильтры диалога выбора exe ядра."""
    exe = f"{name}.exe"
    return exe, [(name, exe), (T.settings.all_files, "*.*")]


def _poll_seconds(text: str) -> float:
    """Интервал опроса процессов 0,1–60 с (запятая или точка) или 0."""
    try:
        sec = float(text.strip().replace(",", "."))
    except ValueError:
        return 0
    return sec if 0.1 <= sec <= 60 else 0


def _port_number(text: str) -> int:
    """Номер порта 1–MAX_PORT или 0."""
    text = text.strip()
    return int(text) if text.isdigit() and 1 <= int(text) <= loopback.MAX_PORT else 0


class SettingsPage:
    def __init__(self, win: "MainWindow") -> None:
        self._win = win
        win.ui.Prefs.can_browse = win.ui.Prefs.can_autostart = winapi.IS_WINDOWS
        self._langs = ["", *texts.LANGS]  # пункты списка «Язык»: '' — как в ОС
        self._lang_names = slint.ListModel(["", *texts.LANGS.values()])
        win.ui.Prefs.languages = self._lang_names
        self._checks = Rows()
        win.ui.Prefs.check_lines = self._checks
        self._show_system_lang()
        self._show()
        win.bind(win.ui.Prefs, browse_xray=self._on_browse_xray, browse_singbox=self._on_browse_singbox,
                 save=self._on_save, apply_language=self._on_apply_language, backup_save=self._on_backup_save,
                 backup_load=self._on_backup_load, check_url=self._on_check_url, port_lock_toggled=self._on_port_lock)

    def _show_system_lang(self) -> None:
        self._lang_names[0] = T.settings.language_system.format(name=texts.LANGS[texts.resolve("")])

    def _apply_language(self) -> None:
        """Язык из настроек, если он не тот, что у текстов: тексты и окно — на нём."""
        lang = self._win.ctrl.store.settings.language
        if texts.resolve(lang) != texts.current():
            texts.use(lang)
            self._win.retranslate()
            self._win.ctrl.sync()   # причины сбоя в состоянии ядер — тоже на новом языке
            self._show_system_lang()

    def _show(self) -> None:
        """Поля формы — из настроек."""
        p, s = self._win.ui.Prefs, self._win.ctrl.store.settings
        p.xray, p.singbox, p.clash_port = s.xray_path, s.singbox_path, str(s.clash_api_port)
        p.lan, p.first_port, p.probe_url, p.ip_url = s.listen_lan, str(s.first_port), s.probe_url, s.ip_url
        p.port_login, p.port_password, p.port_lock = s.port_login, s.port_password, bool(s.port_password)
        p.loglevel, p.tray, p.children, p.block_unknown = s.loglevel, s.close_to_tray, s.children, s.block_unknown
        p.process_poll, p.revive_udp, p.auto_refresh = f"{s.process_poll:g}", s.revive_udp, s.auto_refresh
        p.autostart = autostart.enabled()
        p.language = p.saved_language = self._langs.index(s.language) if s.language in self._langs else 0

    # --- обработчики ---

    def _on_browse_xray(self) -> None:
        self._win.pick_file(*_exe_filter(exes.XRAY), self._on_pick_xray)

    def _on_pick_xray(self, path: str) -> None:
        self._win.ui.Prefs.xray = path

    def _on_browse_singbox(self) -> None:
        self._win.pick_file(*_exe_filter(exes.SINGBOX), self._on_pick_singbox)

    def _on_pick_singbox(self, path: str) -> None:
        self._win.ui.Prefs.singbox = path

    def _on_save(self) -> None:
        p, win = self._win.ui.Prefs, self._win
        ctrl = win.ctrl
        first_port, clash_port = _port_number(p.first_port), _port_number(p.clash_port)
        poll = _poll_seconds(p.process_poll)
        login, password = (p.port_login.strip(), p.port_password.strip()) if p.port_lock \
            else (ctrl.store.settings.port_login, "")
        auth_ok = not p.port_lock or _LOGIN.fullmatch(login) and _PASSWORD.fullmatch(password)
        for ok, error in ((first_port, T.settings.first_port_error), (clash_port, T.settings.clash_port_error),
                          (poll, T.settings.process_poll_error), (auth_ok, T.settings.port_auth_error)):
            if not ok:
                win.toast(error)
                return
        self._on_apply_language()
        old = ctrl.store.settings
        ctrl.update_settings(replace(
            old, xray_path=p.xray.strip(), listen_lan=p.lan, loglevel=p.loglevel,
            port_login=login, port_password=password, probe_url=p.probe_url.strip() or old.probe_url,
            ip_url=p.ip_url.strip() or old.ip_url, first_port=first_port, close_to_tray=p.tray,
            singbox_path=p.singbox.strip(), clash_api_port=clash_port, children=p.children,
            block_unknown=p.block_unknown, process_poll=poll, revive_udp=p.revive_udp, auto_refresh=p.auto_refresh))
        if p.autostart != autostart.enabled():
            try:
                autostart.set_enabled(p.autostart)
            except OSError as e:
                p.autostart = not p.autostart
                win.toast(T.settings.autostart_error.format(error=e), RED)
                return
        win.background(ctrl.check_cores, self._on_checked)

    def _on_apply_language(self) -> None:
        """Галочка у списка «Язык» (только язык) и «Сохранить» (вся форма): сохранить и применить сразу."""
        p = self._win.ui.Prefs
        if p.language == p.saved_language:
            return
        self._win.ctrl.set_language(self._langs[p.language])
        p.saved_language = p.language
        self._apply_language()

    def _on_port_lock(self) -> None:
        """Пароль портов включён: пустые поля — логин по умолчанию и случайный пароль, их можно заменить."""
        p = self._win.ui.Prefs
        if p.port_lock:
            p.port_login = p.port_login or Settings.port_login
            p.port_password = p.port_password or secrets.token_urlsafe(9)

    def _on_check_url(self) -> None:
        """URL из поля (пусто — из настроек) напрямую и через первые _CHECK_GROUPS работающих групп, в пуле окна."""
        ctrl = self._win.ctrl
        url = self._win.ui.Prefs.probe_url.strip() or ctrl.store.settings.probe_url
        groups = [g for g in ctrl.store.groups if ctrl.ports.group_up(g)][:_CHECK_GROUPS]
        labels = [T.settings.check_direct, *(T.settings.check_group.format(group=group_title(g), port=g.port)
                                             for g in groups)]
        self._checks.show([{"text": T.settings.check_running, "tone": GREY}])
        self._win.background(lambda: ctrl.probe.check_url(url, [g.port for g in groups]),
                             lambda results: self._on_url_checked(labels, results))

    def _on_url_checked(self, labels: list[str], results: list[UrlCheck]) -> None:
        lines = [_check_line(label, r) for label, r in zip(labels, results)]
        if len(labels) == 1:
            lines.append({"text": T.settings.check_no_groups, "tone": GREY})
        self._checks.show(lines)

    def _on_backup_save(self) -> None:
        self._win.dialogs.backup(False, self._on_restored)

    def _on_backup_load(self) -> None:
        self._win.dialogs.backup(True, self._on_restored)

    def _on_restored(self) -> None:
        """Архив загружен: настройки могли смениться."""
        self._apply_language()
        self._show()

    def _on_checked(self, result: tuple[bool, str, str]) -> None:
        """Итог `version` ядер (пул окна): настройки уже применены, тост — версии, предупреждение или что не так."""
        ok, versions, notes = result
        if not ok:
            self._win.toast(versions, RED)
        else:
            self._win.toast(T.settings.saved.format(version=notes or versions), YELLOW if notes else GREEN)