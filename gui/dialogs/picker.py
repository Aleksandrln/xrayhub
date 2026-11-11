"""Выбор запущенного приложения поверх диалога правила: те же процессы, что в диалоге «Приложения · группа»."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from gui.kit.menu import ItemList, Label, MenuItem
from common.texts import T
from gui.present import group_title
from gui.procs import Proc, snapshot

if TYPE_CHECKING:
    from gui.window import MainWindow


class AppPicker:
    def __init__(self, win: MainWindow) -> None:
        self._win = win
        self._g = win.ui.Dialogs
        self._list = ItemList(self._g, "picker_")
        self._pick: Callable[[str], None] | None = None
        self._procs: list[Proc] = []
        self._loading = 0   # номер снимка процессов, который строится в фоне; 0 — готов
        self._serial = 0
        win.bind(self._g, picker_picked=self._list.on_pick, picker_searched=self._list.on_search)

    def open(self, on_pick: Callable[[str], None]) -> None:
        """on_pick получает имя exe."""
        self._pick = on_pick
        self._serial += 1
        self._loading = self._serial
        snapshot(self._win, lambda procs, n=self._serial: self._on_snapshot(n, procs))
        self._list.show(self._items)
        self._g.picker = True

    def _on_snapshot(self, serial: int, procs: list[Proc]) -> None:
        if serial != self._loading:
            return
        self._procs, self._loading = [p for p in procs if p.running], 0
        if self._g.picker:
            self._list.refresh()

    def _items(self, query: str) -> list[MenuItem]:
        """Справа — группа, к которой приложение уже привязано."""
        if self._loading:
            return [Label(T.groups.apps_loading)]
        store = self._win.ctrl.store
        out: list[MenuItem] = []
        for p in self._procs:
            if p.fits(query):
                g = (r := store.rules.bound(p.exe)) and store.groups.get(r.group_id)
                out.append(p.row(lambda exe=p.exe: self._on_pick(exe), hint=group_title(g) if g else ""))
        return out

    # --- обработчики ---

    def _on_pick(self, name: str) -> None:
        self._g.picker = False
        if self._pick:
            self._pick(name)
