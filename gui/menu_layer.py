"""Меню окна (слой в app.slint): список пунктов, шапка или заголовок, вложенный список рядом с пунктом."""
from __future__ import annotations

from typing import TYPE_CHECKING

from .kit.menu import ItemList, MenuHead, MenuItem

if TYPE_CHECKING:
    from .window import MainWindow

# Высоты в app.slint: заголовок, шапка с разделителем, отступы рамки.
_TITLE_H, _HEAD_H, _PAD_H = 26, 57, 10


class MenuLayer:
    def __init__(self, win: MainWindow) -> None:
        self._win = win
        m = win.ui.Menu
        self._list = ItemList(m, "")
        self._sub = ItemList(m, "sub_")
        win.bind(m, picked=self._on_picked, sub_picked=self._sub.on_pick, sub_searched=self._sub.on_search)

    def show(self, items: list[MenuItem], title: str, head: MenuHead | None) -> None:
        if not (height := self._list.show(items)):
            return
        m = self._win.ui.Menu
        m.title = title
        m.head_name, m.head_status, m.head_tone, m.head_detail = \
            (head.name, head.status, head.tone, head.detail) if head else ("", "", "", "")
        m.height = height + _PAD_H + (_HEAD_H if head else _TITLE_H if title else 0)
        self._win.ui.open_menu()

    # --- обработчики ---

    def _on_picked(self, key: str) -> None:
        """Пункт со списком — вложенный список рядом (место и подсветку пункта задаёт разметка), иначе действие."""
        if not (item := self._list.item(key)):
            return
        if not isinstance(item.action, list):
            item.action()
            return
        m = self._win.ui.Menu
        m.sub_search = item.search is not None
        m.sub_height = self._sub.show(item.search or item.action) + _PAD_H
        m.sub_shown = True
