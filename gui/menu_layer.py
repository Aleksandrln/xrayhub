"""Меню окна (слой в app.slint): список пунктов, шапка или заголовок, поле поиска, вложенный список рядом
с пунктом."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from .kit.menu import App, Item, ItemList, MenuHead, MenuItem
from .kit.texts import T

if TYPE_CHECKING:
    from .window import MainWindow

# Высоты в app.slint: заголовок, шапка с разделителем, отступы рамки.
_TITLE_H, _HEAD_H, _PAD_H = 26, 61, 10
# Предел высоты меню и вложенного списка, дальше — прокрутка; у меню с поиском — длинные списки.
_LIMIT, _SEARCH_LIMIT = 520, 640


class MenuLayer:
    def __init__(self, win: MainWindow) -> None:
        self._win = win
        m = win.ui.Menu
        self._list = ItemList(m, "")
        self._sub = ItemList(m, "sub_")
        self._open = ""  # id пункта, чей вложенный список открыт
        self._on_delete: Callable[[], None] | None = None
        self._on_rename: Callable[[], None] | None = None
        win.bind(m, picked=self._on_picked, searched=self._on_searched, sub_picked=self._on_sub_picked,
                 sub_searched=self._sub.on_search, head_deleted=self._on_head_deleted, head_renamed=self._on_head_renamed)

    def show(self, items: list[MenuItem] | Callable[[str], list[MenuItem]], title: str, head: MenuHead | None,
             search: str) -> None:
        """search — подсказка поля поиска над пунктами, тогда items — функция «текст → пункты». Высота — по
        пунктам без поиска и при поиске не меняется."""
        if not (height := self._list.show(items)):
            return
        m = self._win.ui.Menu
        m.title = title
        m.head_name, m.head_status, m.head_tone, m.head_detail = \
            (head.name, head.status, head.tone, head.detail) if head else ("", "", "", "")
        self._on_delete = head.on_delete if head else None
        m.head_delete = head.delete_hint if self._on_delete else ""
        self._on_rename = head.on_rename if head else None
        m.head_rename = head.rename_hint if self._on_rename else ""
        m.search, m.placeholder = bool(search), search
        m.limit = _SEARCH_LIMIT if search else _LIMIT
        m.height = height + _PAD_H + (_HEAD_H if head else _TITLE_H if title else 0)
        self._open = ""
        self._win.ui.open_menu()

    def close(self) -> None:
        m = self._win.ui.Menu
        m.shown = m.sub_shown = False
        self._open = m.active = ""

    def _refresh(self) -> None:
        """После пункта, который не закрывает меню: оба списка заново, высоты прежние."""
        self._list.refresh()
        if self._win.ui.Menu.sub_shown:
            self._sub.refresh()

    # --- обработчики ---

    def _on_picked(self, key: str) -> None:
        """Пункт со списком — вложенный список рядом (место и подсветку пункта задаёт разметка), повторный щелчок
        его закрывает; иначе действие."""
        if not (item := self._list.item(key)):
            return
        if not isinstance(item.action, list):
            keep = isinstance(item, App) or isinstance(item, Item) and item.keep
            if not keep:
                self._open = ""
            item.action()
            if keep:
                self._refresh()
            return
        m = self._win.ui.Menu
        if self._open == key:  # разметка уже скрыла список
            self._open = m.active = ""
            return
        self._open = key
        m.sub_title = item.heading
        m.sub_placeholder = item.placeholder or T.groups.menu_search
        m.sub_search = item.search is not None
        m.sub_height = self._sub.show(item.search or item.action) + _PAD_H + (_TITLE_H if item.heading else 0)
        m.sub_shown = True

    def _on_sub_picked(self, key: str) -> None:
        if not (item := self._sub.item(key)) or not callable(item.action):
            return
        item.action()
        if isinstance(item, App) or isinstance(item, Item) and item.keep:
            self._refresh()

    def _on_searched(self, _text: str) -> None:
        """Поиск меню закрывает вложенный список: его пункты могли уйти из меню."""
        m = self._win.ui.Menu
        m.sub_shown = False
        self._open = m.active = ""
        self._list.refresh()

    def _on_head_deleted(self) -> None:
        if self._on_delete:
            self._on_delete()

    def _on_head_renamed(self) -> None:
        if self._on_rename:
            self._on_rename()
