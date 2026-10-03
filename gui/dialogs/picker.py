"""Выбор запущенного приложения: список процессов с поиском поверх диалога."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import slint

from common import winapi

if TYPE_CHECKING:
    from gui.window import MainWindow


class AppPicker:
    def __init__(self, win: MainWindow) -> None:
        self._g = win.ui.Dialogs
        self._pick: Callable[[str], None] | None = None
        self._procs: list[tuple[str, str]] = []  # (имя, путь)
        self._shown: list[tuple[str, str]] = []
        win.bind(self._g, picker_edited=self._on_edited, picker_pick=self._on_pick)

    def open(self, on_pick: Callable[[str], None]) -> None:
        """on_pick получает имя exe."""
        self._pick = on_pick
        found: dict[str, tuple[str, str]] = {}  # имя в нижнем регистре → (имя, путь)
        for name, path in winapi.processes():
            if name and (name.lower() not in found or path and not found[name.lower()][1]):
                found[name.lower()] = (name, path)
        self._procs = sorted(found.values(), key=lambda x: x[0].lower())
        self._g.picker_search = ""
        self._show()
        self._g.picker = True

    def _show(self) -> None:
        q = self._g.picker_search.strip().lower()
        self._shown = [p for p in self._procs if q in p[0].lower() or q in p[1].lower()]
        self._g.picker_items = slint.ListModel([{"name": n, "path": p} for n, p in self._shown])

    # --- обработчики ---

    def _on_edited(self, _text: str) -> None:
        self._show()

    def _on_pick(self, index: int) -> None:
        self._g.picker = False
        if self._pick and 0 <= index < len(self._shown):
            self._pick(self._shown[index][0])
