"""Страница «О программе»: версия, лицензия GPL, ядра, AboutSlint."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING

from common import winapi

if TYPE_CHECKING:
    from gui.window import MainWindow

_ROOT = Path(__file__).resolve().parents[2]  # корень репозитория, в сборке — _internal\
# Исходный код для GPL; тот же URL — в LicenseNotice (deploy/config/*.wxl) и README, «Лицензия».
_SOURCE_URL = "https://github.com/Aleksandrln/xrayhub"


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
        win.bind(win.ui.About, open_license=self._on_open_license, open_source=self._on_open_source)

    def _on_open_license(self) -> None:
        winapi.open_file(str(_license()))

    def _on_open_source(self) -> None:
        winapi.open_file(_SOURCE_URL)
