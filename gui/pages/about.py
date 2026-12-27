"""Страница «О программе»: версия и её обновление, лицензия GPL, ядра, рабочий каталог, AboutSlint, мини-вселенная
(universe.py)."""
from __future__ import annotations

import sys
import time
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import slint

from app.services import updates
from common import paths, winapi
from common.texts import T
from engine.status import State
from gui.kit.theme import ACCENT, GREEN, GREY, RED
from gui.kit.ui import Rows
from .universe import RADIUS, Universe

if TYPE_CHECKING:
    from gui.window import MainWindow

# Исходный код для GPL; тот же URL — в LicenseNotice (deploy/config/*.wxl) и README («Лицензия»).
_SOURCE_URL = f"https://github.com/{updates.REPO}"
_FRAME = timedelta(milliseconds=33)
_MAX_DT = 0.05  # с: после паузы (окно не отрисовывалось) мир не прыгает
_NEWS_MAX = 5                      # пунктов «Что нового» в вопросе об обновлении
_DUE_EVERY = timedelta(hours=1)    # проверка, не пора ли искать обновление (Updates.due)
_DUE_FIRST = timedelta(seconds=15)  # первая — после запуска


def _license() -> Path:
    """LICENSE.txt рядом с exe (кладёт run_build.bat), при запуске из исходников — LICENSE репозитория."""
    near = Path(sys.argv[0]).resolve().parent / "LICENSE.txt"
    return near if near.is_file() else paths.ROOT / "LICENSE"


def _question(news: tuple[str, ...], routing: bool) -> str:
    """Текст вопроса об обновлении: что нового и, если работает sing-box, что сеть будет заблокирована."""
    parts = []
    if news:
        lines = [T.update.notes + ":", *(f"• {n}" for n in news[:_NEWS_MAX])]
        if len(news) > _NEWS_MAX:
            lines.append(T.update.more.format(n=len(news) - _NEWS_MAX))
        parts.append("\n".join(lines))
    if routing:
        parts.append(T.update.routing_ask)
    return "\n\n".join(parts)


class AboutPage:
    def __init__(self, win: "MainWindow") -> None:
        self._win = win
        self._updates = win.ctrl.updates
        win.ui.About.version = self._updates.version
        win.ui.About.source = _SOURCE_URL
        self._universe = Universe()
        self._bodies = Rows()
        win.ui.About.radius = RADIUS
        win.ui.About.stars = slint.ListModel(self._universe.stars())
        win.ui.About.bodies = self._bodies
        self._timer = slint.Timer()
        self._last = 0.0
        self._dir = win.ctrl.store.home
        win.bind(win.ui.About, open_license=self._on_open_license, open_source=self._on_open_source,
                 open_dir=self._on_open_dir, spawn=self._on_spawn, update=self._on_update,
                 cancel_update=self._on_cancel_update, recheck_update=self._on_recheck_update,
                 open_release=self._on_open_release)
        self.show_update()
        self._due = slint.Timer()
        self._due.start(slint.TimerMode.Repeated, _DUE_EVERY, self._on_due)
        slint.Timer.single_shot(_DUE_FIRST, self._on_due)

    def play(self, on: bool) -> None:
        """Мир движется, только пока страница открыта."""
        if on and not self._timer.running:
            self._last = time.monotonic()
            self._bodies.show(self._universe.frame())
            self._timer.start(slint.TimerMode.Repeated, _FRAME, self._on_frame)
        elif not on:
            self._timer.stop()

    def _on_spawn(self, x: float, y: float) -> None:
        self._universe.spawn(x, y)

    def _on_frame(self) -> None:
        now = time.monotonic()
        dt, self._last = min(now - self._last, _MAX_DT), now
        if winapi.minimized():
            return
        self._universe.step(dt)
        self._bodies.show(self._universe.frame())

    def _on_open_license(self) -> None:
        winapi.open_file(str(_license()))

    def _on_open_source(self) -> None:
        winapi.open_file(_SOURCE_URL)

    def _on_open_dir(self) -> None:
        """Каталог программы (Store.home) в проводнике."""
        winapi.open_file(str(self._dir))

    # --- обновление ---

    def show_update(self) -> None:
        """Состояние Updates → строка и кнопки карточки."""
        u, a = self._updates, self._win.ui.About
        r = u.release
        version = r.version if r else ""
        msi = bool(r and r.msi)
        found = T.update.install if msi else T.update.open_page if r else T.update.check
        text, tone, action = {
            updates.IDLE: ("", GREY, T.update.check),
            updates.CHECKING: (T.update.checking, GREY, found),
            updates.LATEST: (T.update.latest, GREEN, T.update.check),
            updates.AVAILABLE: (T.update.available.format(version=version), ACCENT, found),
            updates.DOWNLOADING: (T.update.downloading.format(version=version, percent=int(u.progress * 100)), GREY,
                                  T.update.install),
            updates.PREPARING: (T.update.preparing.format(version=version), GREY, T.update.install),
            updates.READY: (T.update.installing.format(version=version), ACCENT, T.update.install),
            updates.UNGUARDED: (u.error, RED, T.update.retry),
            updates.FAILED: (u.error, RED, T.update.retry if msi else T.update.check),
        }[u.state]
        a.update_text, a.update_tone, a.update_action = text, tone, action
        a.update_busy = u.busy or u.state == updates.READY
        a.update_cancel = u.state == updates.DOWNLOADING
        a.update_notes = bool(r) and u.state != updates.LATEST
        a.update_recheck = bool(r) and u.state in (updates.AVAILABLE, updates.CHECKING, updates.UNGUARDED,
                                                   updates.FAILED)

    def _on_due(self) -> None:
        if self._updates.due():
            self._updates.check(auto=True)

    def _on_update(self) -> None:
        """Кнопка действия: проверить; найдена версия — скачать последнюю (без MSI — страница релиза); сбой — повторить.
        Перед загрузкой — вопрос (_question); сказать нечего — без него."""
        u = self._updates
        r = u.release
        if u.state in (updates.AVAILABLE, updates.UNGUARDED, updates.FAILED) and r and r.msi:
            if text := _question(r.news, self._win.ctrl.tun.status.state == State.RUNNING):
                self._win.confirm(T.update.ask_title.format(version=r.version), text, self._on_download,
                                  T.update.install)
            else:
                u.download()
        elif u.state == updates.AVAILABLE and r:
            winapi.open_file(r.page)
        else:
            u.check()

    def _on_download(self) -> None:
        self._updates.download()

    def _on_cancel_update(self) -> None:
        self._updates.cancel()

    def _on_recheck_update(self) -> None:
        self._updates.check()

    def _on_open_release(self) -> None:
        if self._updates.release:
            winapi.open_file(self._updates.release.page)
