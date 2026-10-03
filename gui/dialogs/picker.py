"""Выбор запущенного приложения: список процессов с поиском поверх диалога."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from common import winapi
from gui.kit.menu import Item, ItemList, MenuItem

if TYPE_CHECKING:
    from gui.window import MainWindow


class AppPicker:
    def __init__(self, win: MainWindow) -> None:
        self._g = win.ui.Dialogs
        self._list = ItemList(self._g, "picker_")
        self._pick: Callable[[str], None] | None = None
        self._procs: list[tuple[str, str]] = []  # (имя, путь)
        win.bind(self._g, picker_picked=self._list.on_pick, picker_searched=self._list.on_search)

    def open(self, on_pick: Callable[[str], None]) -> None:
        """on_pick получает имя exe."""
        self._pick = on_pick
        found: dict[str, tuple[str, str]] = {}  # имя в нижнем регистре → (имя, путь)
        for name, path in winapi.processes():
            if name and (name.lower() not in found or path and not found[name.lower()][1]):
                found[name.lower()] = (name, path)
        self._procs = sorted(found.values(), key=lambda x: x[0].lower())
        self._list.show(self._items)
        self._g.picker = True

    def _items(self, query: str) -> list[MenuItem]:
        q = query.strip().lower()
        return [Item(name, lambda name=name: self._on_pick(name), detail=path or "—")
                for name, path in self._procs if q in name.lower() or q in path.lower()]

    # --- обработчики ---

    def _on_pick(self, name: str) -> None:
        self._g.picker = False
        if self._pick:
            self._pick(name)
