"""Боковой список (SidePanel в list.slint): у пункта меню, строки диалога или кнопки. Один на окно: у меню — список
пункта со стрелкой, у диалогов и кнопок — панель серверов."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from .kit.menu import TITLE_H, App, Fold, Item, ItemList, MenuItem
from common.texts import T

if TYPE_CHECKING:
    from .window import MainWindow


class SideList:
    """Место (Side.x, left, y) задаёт разметка того, что открывает список. Высота — по строкам без поиска: поиск
    её не меняет, сворачивание раздела (Fold) — меняет. Пункт без keep закрывает список (и меню, открывшее его)."""

    def __init__(self, win: MainWindow) -> None:
        self._g = win.ui.Side
        self._list = ItemList(self._g, "")
        self._heading = False
        win.bind(self._g, picked=self._on_picked, searched=self._list.on_search)

    def open(self, items: list[MenuItem] | Callable[[str], list[MenuItem]], heading: str = "",
             placeholder: str = "") -> None:
        """items — пункты или функция «текст поиска → пункты» (тогда над ними поле поиска)."""
        g = self._g
        g.heading, g.search = heading, callable(items)
        g.placeholder = placeholder or T.groups.menu_search
        self._heading = bool(heading)
        if not (height := self._list.show(items)):
            self.close()
            return
        g.height = height + (TITLE_H if heading else 0)
        g.serial += 1
        g.shown = True

    def close(self) -> None:
        self._g.shown = False

    def refresh(self, items: list[MenuItem] | Callable[[str], list[MenuItem]]) -> None:
        """Открыт список items — пункты и высота заново: данные пришли из фона."""
        if self._g.shown and self._list.shows(items):
            self._g.height = self._list.refresh() + (TITLE_H if self._heading else 0)

    def _on_picked(self, key: str) -> None:
        if not (item := self._list.item(key)) or not callable(item.action):
            return
        if not (isinstance(item, App | Fold) or isinstance(item, Item) and item.keep):
            self.close()
            item.action()
            return
        item.action()
        height = self._list.refresh()
        if isinstance(item, Fold):
            self._g.height = height + (TITLE_H if self._heading else 0)
