"""Меню окна (слой в app.slint): пункты → строки MenuEntry, высота, вложенный список рядом с пунктом, поиск."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import slint

from .kit.flags import flag
from .kit.menu import Item, Label, MenuHead, MenuItem, icon

if TYPE_CHECKING:
    from .window import MainWindow

# Высоты строк (app.slint): пункт, пункт со второй строкой, разделитель, пояснение, заголовок раздела, заголовок,
# шапка с разделителем, поле поиска, отступы рамки.
_ITEM_H, _TALL_H, _SEP_H, _NOTE_H, _LABEL_H, _TITLE_H, _HEAD_H, _SEARCH_H, _PAD_H = 30, 42, 9, 62, 24, 26, 57, 38, 10
_BLANK = {"text": "", "id": "", "separator": False, "submenu": False, "panel": False, "checked": False,
          "note": False, "label": False, "has_icon": False, "hint": "", "danger": False, "mono": False,
          "has_flag": False, "dot": "", "detail": "", "right": "", "right_tone": ""}


class MenuLayer:
    def __init__(self, win: MainWindow) -> None:
        self._win = win
        self._actions: dict[str, Item] = {}  # id строки → пункт
        self._sub: dict[str, Item] = {}      # то же у вложенного списка
        self._search: Callable[[str], list[MenuItem]] | None = None
        self._sub_search: Callable[[str], list[MenuItem]] | None = None
        win.bind(win.ui.Menu, picked=self._on_picked, searched=self._on_searched, sub_picked=self._on_sub_picked,
                 sub_searched=self._on_sub_searched)

    def show(self, items: list[MenuItem], title: str, head: MenuHead | None,
             search: Callable[[str], list[MenuItem]] | None) -> None:
        entries, actions = _entries(items)
        if not entries:
            return
        self._actions, self._search = actions, search
        m = self._win.ui.Menu
        m.title = title
        m.head_name, m.head_status, m.head_tone, m.head_detail = \
            (head.name, head.status, head.tone, head.detail) if head else ("", "", "", "")
        m.search, m.query = search is not None, ""
        m.height = _height(entries) + (_HEAD_H if head else _TITLE_H if title else 0) + (_SEARCH_H if search else 0)
        m.items = slint.ListModel(entries)
        self._win.ui.open_menu()

    def _open_sub(self, item: Item) -> None:
        """Вложенный список рядом с пунктом; место и подсветку пункта задаёт разметка."""
        entries, self._sub = _entries(item.action)
        self._sub_search = item.search
        m = self._win.ui.Menu
        m.sub_search, m.sub_query = item.search is not None, ""
        m.sub_height = _height(entries) + (_SEARCH_H if item.search else 0)
        m.sub_items = slint.ListModel(entries)
        m.sub_shown = True

    # --- обработчики ---

    def _on_picked(self, key: str) -> None:
        if not (item := self._actions.get(key)):
            return
        if isinstance(item.action, list):
            self._open_sub(item)
        else:
            item.action()

    def _on_sub_picked(self, key: str) -> None:
        """Вложенный список — одного уровня: его пункты — действия."""
        if (item := self._sub.get(key)) and callable(item.action):
            item.action()

    def _on_searched(self, query: str) -> None:
        if self._search:
            entries, self._actions = _entries(self._search(query))
            self._win.ui.Menu.items = slint.ListModel(entries)

    def _on_sub_searched(self, query: str) -> None:
        if self._sub_search:
            entries, self._sub = _entries(self._sub_search(query))
            self._win.ui.Menu.sub_items = slint.ListModel(entries)


def _entries(items: list[MenuItem]) -> tuple[list[dict], dict[str, Item]]:
    """Строки MenuEntry и пункты по id строки."""
    actions: dict[str, Item] = {}
    entries: list[dict] = []
    blank = _BLANK | {"icon": icon(""), "flag": flag("")}
    for item in items:
        if item == "-":
            if entries and not entries[-1]["separator"]:
                entries.append(blank | {"separator": True})
            continue
        if item and isinstance(item, tuple) and len(item) == 1:
            entries.append(blank | {"text": item[0], "note": True})
            continue
        if isinstance(item, Label):
            entries.append(blank | {"text": item.text, "label": True})
            continue
        if not item:
            continue
        if isinstance(item, tuple):
            text, action, *mark = item
            item = Item(text, action, checked=bool(mark and mark[0]))
        if isinstance(item.action, list) and not item.action:
            continue
        key = str(len(actions))
        actions[key] = item
        entries.append(blank | {"text": item.text, "id": key, "checked": item.checked, "hint": item.hint,
                                "submenu": item.panel or isinstance(item.action, list), "panel": item.panel,
                                "icon": icon(item.icon), "has_icon": bool(item.icon), "danger": item.danger,
                                "mono": item.mono, "flag": flag(item.flag), "has_flag": bool(item.flag),
                                "dot": item.dot, "detail": item.detail, "right": item.right,
                                "right_tone": item.right_tone})
    while entries and entries[-1]["separator"]:
        entries.pop()
    return entries, actions


def _height(entries: list[dict]) -> int:
    """Высота строк с отступами рамки."""
    return sum(_SEP_H if e["separator"] else _NOTE_H if e["note"] else _LABEL_H if e["label"]
               else _TALL_H if e["detail"] else _ITEM_H for e in entries) + _PAD_H
