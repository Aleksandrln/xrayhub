"""Страница «Лог»: вывод ядра и сообщения приложения; они же — в файле лога."""
from __future__ import annotations

import time
from typing import TYPE_CHECKING

from common import applog, winapi
from gui.kit.ui import Rows

if TYPE_CHECKING:
    from gui.window import MainWindow

_LOG_LIMIT = 3000


class LogPage:
    def __init__(self, win: "MainWindow") -> None:
        self._win = win
        self._lines = Rows()
        win.ui.Log.lines = self._lines
        win.bind(win.ui.Log, clear=self._on_clear, copy=self._on_copy, show_file=self._on_show_file)

    def append(self, text: str) -> None:
        """На странице — со временем до секунд, в файле лога (common.applog) — с датой и миллисекундами."""
        applog.write(text)
        lines = text.splitlines() or [""]
        lines[0] = f"{time.strftime('%H:%M:%S')} {lines[0]}"
        for line in lines:
            self._lines.append(line)
        self._lines.drop_first(self._lines.row_count() - _LOG_LIMIT)
        self._win.later(self._scroll_end)

    def _scroll_end(self) -> None:
        self._win.ui.scroll_log_end()

    # --- обработчики ---

    def _on_clear(self) -> None:
        self._lines.show([])

    def _on_copy(self) -> None:
        self._win.on_copy("\n".join(self._lines.items))

    def _on_show_file(self) -> None:
        """Файл лога (Store.log) выделен в проводнике: в нём весь сеанс, на странице — последние _LOG_LIMIT строк."""
        winapi.show_file(str(self._win.ctrl.store.log))
