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
        win.ui.Prefs.router_note = T.settings.router_note.format(version="…")   # до check_cores
        self._show()
        win.bind(win.ui.Prefs, browse_xray=self._on_browse_xray, save=self._on_save,
                 apply_language=self._on_apply_language, backup_save=self._on_backup_save,
                 backup_load=self._on_backup_load, check_url=self._on_check_url, port_lock_toggled=self._on_port_lock,
                 apply_port_auth=self._on_apply_port_auth)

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

    def check_cores(self) -> None:
        """Страница открыта, сменился язык, загружен архив: версии ядер и что с ними не так, в пуле окна."""
        self._win.background(self._win.ctrl.check_cores, self._show_cores)

    def _show_cores(self, cores: tuple[exes.XrayPick, tuple[bool, str]]) -> None:
        """Предупреждение под путём к xray; подсказка «sing-box» — версия или почему он не запускается."""
        p, (xray, (ok, router)) = self._win.ui.Prefs, cores
        p.xray_warning = xray.note
        p.router_note = T.settings.router_note.format(version=exes.number(router)) if ok else router

    def _show(self) -> None:
        """Поля формы — из настроек; saved — с чем разметка их сравнивает."""
        p, s = self._win.ui.Prefs, self._win.ctrl.store.settings
        p.saved = saved = {"xray": s.xray_path, "lan": s.listen_lan, "first_port": str(s.first_port),
                           "probe_url": s.probe_url, "ip_url": s.ip_url, "loglevel": s.loglevel,
                           "tray": s.close_to_tray, "auto_refresh": s.auto_refresh, "autostart": autostart.enabled()}
        for name, value in saved.items():
            setattr(p, name, value)
        p.port_login, p.port_password, p.port_lock = s.port_login, s.port_password, bool(s.port_password)
        self._show_saved_port_auth()
        p.language = p.saved_language = self._langs.index(s.language) if s.language in self._langs else 0

    def _show_saved_port_auth(self) -> None:
        """С чем разметка сравнивает пароль портов в форме."""
        p, s = self._win.ui.Prefs, self._win.ctrl.store.settings
        p.saved_port_login, p.saved_port_password = s.port_login, s.port_password

    def _port_auth(self) -> tuple[str, str] | None:
        """Логин и пароль портов из формы ('' — без пароля); None — недопустимые."""
        p = self._win.ui.Prefs
        if not p.port_lock:
            return self._win.ctrl.store.settings.port_login, ""
        p.port_login, p.port_password = p.port_login.strip(), p.port_password.strip()
        ok = _LOGIN.fullmatch(p.port_login) and _PASSWORD.fullmatch(p.port_password)
        return (p.port_login, p.port_password) if ok else None

    # --- обработчики ---

    def _on_browse_xray(self) -> None:
        exe = f"{exes.XRAY}.exe"
        self._win.pick_file(exe, [(exes.XRAY, exe), (T.settings.all_files, "*.*")], self._on_pick_xray)

    def _on_pick_xray(self, path: str) -> None:
        self._win.ui.Prefs.xray = path

    def _on_save(self) -> None:
        p, win = self._win.ui.Prefs, self._win
        ctrl = win.ctrl
        first_port = _port_number(p.first_port)
        auth = self._port_auth()
        for ok, error in ((first_port, T.settings.first_port_error), (auth, T.settings.port_auth_error)):
            if not ok:
                win.toast(error)
                return
        self._save_language()
        old = ctrl.store.settings
        xray = p.xray.strip() or exes.find_exe(exes.XRAY)   # поле очищено — встроенный
        ctrl.update_settings(replace(
            old, xray_path=xray, listen_lan=p.lan, loglevel=p.loglevel,
            port_login=auth[0], port_password=auth[1], probe_url=p.probe_url.strip() or old.probe_url,
            ip_url=p.ip_url.strip() or old.ip_url, first_port=first_port, close_to_tray=p.tray,
            auto_refresh=p.auto_refresh))
        autostart_error = ""
        if p.autostart != autostart.enabled():
            try:
                autostart.set_enabled(p.autostart)
            except OSError as e:
                autostart_error = T.settings.autostart_error.format(error=e)
        self._show()   # в полях — то, что сохранено: без пробелов по краям, вместо пустых — прежние
        if autostart_error:
            win.toast(autostart_error, RED)
            self.check_cores()   # без тоста «Сохранено»
            return
        win.background(ctrl.check_cores, self._on_checked)

    def _save_language(self) -> None:
        """Язык из формы: сохранить и применить сразу."""
        p = self._win.ui.Prefs
        if p.language == p.saved_language:
            return
        self._win.ctrl.set_language(self._langs[p.language])
        p.saved_language = p.language
        self._apply_language()

    def _on_apply_language(self) -> None:
        """Галочка у списка «Язык»: только язык. Предупреждения о ядрах — тоже на нём."""
        self._save_language()
        self.check_cores()

    def _on_port_lock(self) -> None:
        """Пароль портов включён: пустые поля — логин по умолчанию и случайный пароль, их можно заменить."""
        p = self._win.ui.Prefs
        if p.port_lock:
            p.port_login = p.port_login or Settings.port_login
            p.port_password = p.port_password or secrets.token_urlsafe(9)

    def _on_apply_port_auth(self) -> None:
        """Галочка у «Подключаться к портам по паролю»: сохранить и применить только пароль портов."""
        ctrl = self._win.ctrl
        auth = self._port_auth()
        if not auth:
            self._win.toast(T.settings.port_auth_error)
            return
        ctrl.update_settings(replace(ctrl.store.settings, port_login=auth[0], port_password=auth[1]))
        self._show_saved_port_auth()

    def _on_check_url(self) -> None:
        """URL из поля (пусто — из настроек) напрямую и через первые _CHECK_GROUPS работающих групп, в пуле окна."""
        ctrl = self._win.ctrl
        url = self._win.ui.Prefs.probe_url.strip() or ctrl.store.settings.probe_url
        groups = [g for g in ctrl.store.groups if ctrl.ports.group_up(g)][:_CHECK_GROUPS]
        labels = [T.rules.direct, *(T.settings.check_group.format(group=group_title(g)) for g in groups)]
        self._checks.show([{"text": T.settings.check_running, "tone": GREY}])
        self._win.background(lambda: ctrl.probe.check_url(url, groups),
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
        self.check_cores()

    def _on_checked(self, cores: tuple[exes.XrayPick, tuple[bool, str]]) -> None:
        """Настройки сохранены и уже применены: тост — версии ядер, предупреждения или почему xray не работает."""
        self._show_cores(cores)
        xray, (ok, router) = cores
        if not xray.version:
            self._win.toast(xray.note, RED)
            return
        notes = " · ".join(n for n in (xray.note, "" if ok else router) if n)
        versions = f"{exes.XRAY} {xray.version} · sing-box {exes.number(router)}"
        self._win.toast(T.settings.saved.format(version=notes or versions), YELLOW if notes else GREEN)