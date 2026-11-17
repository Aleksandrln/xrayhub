"""Страница «О программе»: версия, лицензия GPL, ядра, рабочий каталог, AboutSlint, мини-вселенная (universe.py)."""
from __future__ import annotations

import sys
import time
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import slint

from common import winapi
from gui.kit.ui import Rows
from .universe import RADIUS, Universe

if TYPE_CHECKING:
    from gui.window import MainWindow

_ROOT = Path(__file__).resolve().parents[2]  # корень репозитория, в сборке — _internal\
# Исходный код для GPL; тот же URL — в LicenseNotice (deploy/config/*.wxl) и README («Лицензия»).
_SOURCE_URL = "https://github.com/Aleksandrln/xrayhub"
_FRAME = timedelta(milliseconds=33)
_MAX_DT = 0.05  # с: после паузы (окно не отрисовывалось) мир не прыгает


def _app_version() -> str:
    """deploy/config/version.txt — в сборке в datas спецификации."""
    try:
        return (_ROOT / "deploy" / "config" / "version.txt").read_text("utf-8").strip()
    except OSError:
        return ""


def _license() -> Path:
    """LICENSE.txt рядом с exe (кладёт run_build.bat), при запуске из исходников — LICENSE репозитория."""
    near = Path(sys.argv[0]).resolve().parent / "LICENSE.txt"
    return near if near.is_file() else _ROOT / "LICENSE"


class AboutPage:
    def __init__(self, win: "MainWindow") -> None:
        win.ui.About.version = _app_version()
        win.ui.About.source = _SOURCE_URL
        self._universe = Universe()
        self._bodies = Rows()
        win.ui.About.radius = RADIUS
        win.ui.About.stars = slint.ListModel(self._universe.stars())
        win.ui.About.bodies = self._bodies
        self._timer = slint.Timer()
        self._last = 0.0
        self._dir = win.ctrl.store.path.parent
        win.bind(win.ui.About, open_license=self._on_open_license, open_source=self._on_open_source,
                 open_dir=self._on_open_dir, spawn=self._on_spawn)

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
        """Каталог состояния (Store.path) в проводнике."""
        winapi.open_file(str(self._dir))
