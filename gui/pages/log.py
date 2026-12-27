"""Страница «Лог»: вывод ядер и сообщения приложения с фильтром по уровню, источнику и тексту; они же — в файле
лога."""
from __future__ import annotations

import re
import time
from typing import TYPE_CHECKING, NamedTuple

from common import applog, winapi
from common.texts import T
from gui.kit.theme import RED, TEXT, YELLOW
from gui.kit.ui import Rows

if TYPE_CHECKING:
    from gui.window import MainWindow

_LOG_LIMIT = 3000   # строк: предупреждений и ошибок и отдельно остальных — частые «Info» не вытесняют ошибки
_DEBUG, _INFO, _WARNING, _ERROR = range(4)
_THRESHOLDS = {"all": _DEBUG, "info": _INFO, "warning": _WARNING, "error": _ERROR}   # кнопка → наименьший уровень
_TONES = {_WARNING: YELLOW, _ERROR: RED}
# Уровень после префикса источника: xray — «[Info]», sing-box и сообщения XrayHub — «INFO».
_MARK = re.compile(r"\[.*?\] (?:\[(Debug|Info|Warning|Error)\]|(TRACE|DEBUG|INFO|WARN|ERROR|FATAL|PANIC)\b)")
# Пометка → уровень; остальные (ERROR, FATAL, PANIC) — ошибки.
_MARK_LEVELS = {"trace": _DEBUG, "debug": _DEBUG, "info": _INFO, "warn": _WARNING, "warning": _WARNING}
_CRASH = re.compile(r"\[(?:xray|sing-box)\b[^]]*\] (?:Failed to start|panic:|fatal error:)")  # падение ядра: без уровня
_SOURCE = re.compile(r"\[(xray|sing-box)(?: :\d+)?\] ")


class _Line(NamedTuple):
    text: str
    level: int
    source: str   # xray, sing-box или app — сам XrayHub

    @property
    def important(self) -> bool:
        """Предупреждение или ошибка."""
        return self.level >= _WARNING

    @property
    def row(self) -> dict:
        return {"text": self.text, "tone": _TONES.get(self.level, TEXT)}


def _oldest(lines: list[_Line], important: bool) -> int:
    return next(i for i, line in enumerate(lines) if line.important == important)


def _level(text: str) -> int:
    """Уровень сообщения; не указан — info."""
    if text.startswith((T.app.log_error, T.app.log_crash)) or _CRASH.match(text):
        return _ERROR
    return _MARK_LEVELS.get((m[1] or m[2]).lower(), _ERROR) if (m := _MARK.match(text)) else _INFO


class LogPage:
    def __init__(self, win: "MainWindow") -> None:
        self._win = win
        self._all: list[_Line] = []
        self._counts = {True: 0, False: 0}   # строк в _all по _Line.important
        self._shown: list[_Line] = []   # прошедшие фильтр, по одной на строку _rows
        self._rows = Rows()
        win.ui.Log.lines = self._rows
        win.bind(win.ui.Log, clear=self._on_clear, copy=self._on_copy, show_file=self._on_show_file,
                 filter_changed=self._on_filter)

    def _passes(self, line: _Line) -> bool:
        log = self._win.ui.Log
        return (line.level >= _THRESHOLDS[log.level] and log.source in ("all", line.source)
                and log.search.strip().casefold() in line.text.casefold())

    def append(self, text: str) -> None:
        """На странице — со временем до секунд, в файле лога (common.applog) — с датой и миллисекундами. Уровень и
        источник многострочного сообщения — по первой строке."""
        applog.write(text)
        level, source = _level(text), m[1] if (m := _SOURCE.match(text)) else "app"
        lines = text.splitlines() or [""]
        lines[0] = f"{time.strftime('%H:%M:%S')} {lines[0]}"
        for line in (_Line(s, level, source) for s in lines):
            self._all.append(line)
            self._counts[line.important] += 1
            if self._passes(line):
                self._shown.append(line)
                self._rows.append(line.row)
            if self._counts[line.important] > _LOG_LIMIT:
                self._drop_oldest(line.important)
        self._win.later(self._scroll_end)

    def _drop_oldest(self, important: bool) -> None:
        """Самая старая строка своего вида: если она прошла фильтр, то и среди показанных — первая этого вида."""
        self._counts[important] -= 1
        if self._passes(self._all.pop(_oldest(self._all, important))):
            row = _oldest(self._shown, important)
            del self._shown[row]
            self._rows.drop(row)

    def _scroll_end(self) -> None:
        self._win.ui.scroll_log_end()

    # --- обработчики ---

    def _on_filter(self) -> None:
        self._shown = [line for line in self._all if self._passes(line)]
        self._rows.show([line.row for line in self._shown])
        self._win.later(self._scroll_end)

    def _on_clear(self) -> None:
        self._all.clear()
        self._counts = {True: 0, False: 0}
        self._on_filter()

    def _on_copy(self) -> None:
        """Показанные строки: с фильтром — только прошедшие его."""
        self._win.on_copy("\n".join(line.text for line in self._shown))

    def _on_show_file(self) -> None:
        """Файл лога (Store.log) выделен в проводнике: в нём весь сеанс, на странице — последние строки (_LOG_LIMIT)."""
        winapi.show_file(str(self._win.ctrl.store.log))
