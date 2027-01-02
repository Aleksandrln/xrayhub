"""Меню окна (MenuLayer в kit/menu.slint): список пунктов, шапка или заголовок; список пункта со стрелкой —
боковой (gui/side.py)."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import slint

from .kit.menu import TITLE_H, Item, ItemList, MenuHead, MenuItem, keeps_open

if TYPE_CHECKING:
    from .window import MainWindow

# Высоты в ui/kit/menu.slint: шапка с разделителем, отступы рамки.
_HEAD_H, _PAD_H = 61, 10
# Метки шапки — по оценке ширины в ui/kit/menu.slint (меню до 480px): место под имя и метки, знак имени и метки, поля и
# промежуток метки, метка «+N».
_TAGS_ROOM, _NAME_CH, _TAG_CH, _TAG_PAD, _MORE_W = 410, 8, 6.2, 14, 34


def _fit_tags(name: str, tags: tuple[str, ...]) -> tuple[list[str], int]:
    """Метки, которые помещаются после имени, и число остальных."""
    room = _TAGS_ROOM - len(name) * _NAME_CH
    for i, t in enumerate(tags):
        room -= len(t) * _TAG_CH + _TAG_PAD
        if room < (_MORE_W if i < len(tags) - 1 else 0):
            return list(tags[:i]), len(tags) - i
    return list(tags), 0


class MenuLayer:
    def __init__(self, win: MainWindow) -> None:
        self._win = win
        m = win.ui.Menu
        self._list = ItemList(m, "")
        self._on_delete: Callable[[], None] | None = None
        self._on_more: Callable[[], None] | None = None
        win.bind(m, picked=self._on_picked, head_deleted=self._on_head_deleted, head_more_clicked=self._on_head_more)

    def show(self, items: list[MenuItem], title: str, head: MenuHead | None, beside: bool) -> None:
        if not (height := self._list.show(items)):
            return
        m = self._win.ui.Menu
        m.title = title
        m.head_name, m.head_status, m.head_tone, m.head_detail = \
            (head.name, head.status, head.tone, head.detail) if head else ("", "", "", "")
        self._on_delete = head.on_delete if head else None
        m.head_delete = head.delete_hint if self._on_delete else ""
        tags, more = _fit_tags(head.name, head.tags) if head else ([], 0)
        self._on_more = head.on_more if head and more else None
        m.head_tags = slint.ListModel(tags)
        m.head_more = f"+{more}" if more else ""
        m.head_more_hint = head.more_hint if head and more else ""
        top = _HEAD_H if head else TITLE_H if title else 0
        m.height = height + _PAD_H + top
        m.beside = beside
        m.first_mid = _PAD_H // 2 + top + self._list.first / 2
        self._win.ui.open_menu()

    def close(self) -> None:
        m = self._win.ui.Menu
        m.shown = False
        m.active = ""
        self._win.side.close()

    # --- обработчики ---

    def _on_picked(self, key: str) -> None:
        """Пункт со списком — боковой список рядом (место, подсветку пункта и открытие наведением обрабатывает
        разметка); иначе действие, после пункта keep меню перестраивается."""
        if not (item := self._list.item(key)):
            return
        if isinstance(item, Item) and isinstance(item.action, list):
            self._win.side.open(item.search or item.action)
            return
        item.action()
        if keeps_open(item):
            self._list.refresh()

    def _on_head_deleted(self) -> None:
        if self._on_delete:
            self._on_delete()

    def _on_head_more(self) -> None:
        if self._on_more:
            self._on_more()
