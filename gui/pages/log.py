"""Страница «Лог»: вывод ядер и сообщения приложения с фильтром по уровню, источнику и тексту; они же — в файле
лога."""
from __future__ import annotations

import itertools
import re
import time
from collections import deque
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
    number: int   # порядок в логе: предупреждения с ошибками и остальные строки хранятся отдельно
    level: int
    source: str   # xray, sing-box или app — сам XrayHub
    row: dict     # LogRow


def _level(text: str) -> int:
    """Уровень сообщения; не указан — info."""
    if text.startswith((T.app.log_error, T.app.log_crash)) or _CRASH.match(text):
        return _ERROR
    return _MARK_LEVELS.get((m[1] or m[2]).lower(), _ERROR) if (m := _MARK.match(text)) else _INFO


class LogPage:
    def __init__(self, win: "MainWindow") -> None:
        self._win = win
        self._numbers = itertools.count()
        self._important: deque[_Line] = deque(maxlen=_LOG_LIMIT)   # предупреждения и ошибки
        self._other: deque[_Line] = deque(maxlen=_LOG_LIMIT)
        self._rows = Rows()   # прошедшие фильтр
        win.ui.Log.lines = self._rows
        win.bind(win.ui.Log, clear=self._on_clear, copy=self._on_copy, show_file=self._on_show_file,
                 filter_changed=self._on_filter)

    def _passed(self, lines: list[_Line]) -> list[dict]:
        """Строки таблицы для прошедших фильтр."""
        log = self._win.ui.Log
        level, source, search = _THRESHOLDS[log.level], log.source, log.search.strip().casefold()
        return [line.row for line in lines if line.level >= level and source in ("all", line.source)
                and search in line.row["text"].casefold()]

    def append(self, text: str) -> None:
        """На странице — со временем до секунд, в файле лога (common.applog) — с датой и миллисекундами. Уровень и
        источник многострочного сообщения — по первой строке."""
        applog.write(text)
        level, source = _level(text), m[1] if (m := _SOURCE.match(text)) else "app"
        kept, tone = self._important if level >= _WARNING else self._other, _TONES.get(level, TEXT)
        lines = text.splitlines() or [""]
        lines[0] = f"{time.strftime('%H:%M:%S')} {lines[0]}"
        for s in lines:
            if len(kept) == kept.maxlen:   # самую старую вытеснит новая
                for row in self._passed([kept[0]]):
                    self._rows.drop(self._rows.items.index(row))
            line = _Line(next(self._numbers), level, source, {"text": s, "tone": tone})
            kept.append(line)
            for row in self._passed([line]):
                self._rows.append(row)
        self._win.later(self._scroll_end)

    def _scroll_end(self) -> None:
        self._win.ui.scroll_log_end()

    # --- обработчики ---

    def _on_filter(self) -> None:
        self._rows.show(self._passed(sorted([*self._important, *self._other])))
        self._win.later(self._scroll_end)

    def _on_clear(self) -> None:
        self._important.clear()
        self._other.clear()
        self._on_filter()

    def _on_copy(self) -> None:
        """Показанные строки: с фильтром — только прошедшие его."""
        self._win.on_copy("\n".join(row["text"] for row in self._rows.items))

    def _on_show_file(self) -> None:
        """Файл лога (Store.log) выделен в проводнике: в нём весь сеанс, на странице — последние строки (_LOG_LIMIT)."""
        winapi.show_file(str(self._win.ctrl.store.log))
