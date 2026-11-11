"""Меню окна (слой в app.slint): список пунктов, шапка или заголовок; список пункта со стрелкой — боковой
(gui/side.py)."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import slint

from .kit.menu import TITLE_H, App, Fold, Item, ItemList, MenuHead, MenuItem

if TYPE_CHECKING:
    from .window import MainWindow

# Высоты в app.slint: шапка с разделителем, строка списка шапки, отступы рамки.
_HEAD_H, _LINE_H, _PAD_H = 61, 18, 10


class MenuLayer:
    def __init__(self, win: MainWindow) -> None:
        self._win = win
        m = win.ui.Menu
        self._list = ItemList(m, "")
        self._on_delete: Callable[[], None] | None = None
        win.bind(m, picked=self._on_picked, head_deleted=self._on_head_deleted)

    def show(self, items: list[MenuItem], title: str, head: MenuHead | None) -> None:
        if not (height := self._list.show(items)):
            return
        m = self._win.ui.Menu
        m.title = title
        m.head_name, m.head_status, m.head_tone, m.head_detail = \
            (head.name, head.status, head.tone, head.detail) if head else ("", "", "", "")
        lines = head.lines if head else ()
        m.head_lines = slint.ListModel(list(lines))
        self._on_delete = head.on_delete if head else None
        m.head_delete = head.delete_hint if self._on_delete else ""
        m.height = height + _PAD_H + (_HEAD_H + _LINE_H * len(lines) if head else TITLE_H if title else 0)
        self._win.ui.open_menu()

    def close(self) -> None:
        m = self._win.ui.Menu
        m.shown = False
        m.active = ""
        self._win.side.close()

    # --- обработчики ---

    def _on_picked(self, key: str) -> None:
        """Пункт со списком — боковой список рядом (место, подсветку пункта и повторный щелчок обрабатывает
        разметка); иначе действие, после пункта keep меню перестраивается."""
        if not (item := self._list.item(key)):
            return
        if isinstance(item, Item) and isinstance(item.action, list):
            self._win.side.open(item.search or item.action)
            return
        item.action()
        if isinstance(item, App | Fold) or isinstance(item, Item) and item.keep:
            self._list.refresh()

    def _on_head_deleted(self) -> None:
        if self._on_delete:
            self._on_delete()
