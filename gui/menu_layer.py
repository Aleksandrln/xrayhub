"""Меню окна (слой в app.slint): пункты → строки MenuEntry, высота, вложенные меню, поиск."""
from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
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
        self._actions: dict[str, tuple[str, Callable | list]] = {}  # id строки → (текст, действие)
        self._search: Callable[[str], list[MenuItem]] | None = None
        win.bind(win.ui.Menu, picked=self._on_picked, searched=self._on_searched)

    def show(self, items: list[MenuItem], title: str, head: MenuHead | None,
             search: Callable[[str], list[MenuItem]] | None) -> None:
        entries = self._entries(items)
        if not entries:
            return
        self._search = search
        m = self._win.ui.Menu
        m.title = title
        m.head_name, m.head_status, m.head_tone, m.head_detail = \
            (head.name, head.status, head.tone, head.detail) if head else ("", "", "", "")
        m.search, m.query = search is not None, ""
        m.height = (sum(_SEP_H if e["separator"] else _NOTE_H if e["note"] else _LABEL_H if e["label"]
                        else _TALL_H if e["detail"] else _ITEM_H for e in entries)
                    + (_HEAD_H if head else _TITLE_H if title else 0) + (_SEARCH_H if search else 0) + _PAD_H)
        m.items = slint.ListModel(entries)
        self._win.ui.open_menu()

    def _entries(self, items: list[MenuItem]) -> list[dict]:
        """Строки MenuEntry; действия пунктов — в _actions по id строки."""
        self._actions = {}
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
            key = str(len(self._actions))
            self._actions[key] = (item.text, item.action)
            entries.append(blank | {"text": item.text, "id": key, "checked": item.checked, "hint": item.hint,
                                    "submenu": item.panel or isinstance(item.action, list), "panel": item.panel,
                                    "icon": icon(item.icon), "has_icon": bool(item.icon), "danger": item.danger,
                                    "mono": item.mono, "flag": flag(item.flag), "has_flag": bool(item.flag),
                                    "dot": item.dot, "detail": item.detail, "right": item.right,
                                    "right_tone": item.right_tone})
        while entries and entries[-1]["separator"]:
            entries.pop()
        return entries

    # --- обработчики ---

    def _on_picked(self, key: str) -> None:
        if not (entry := self._actions.get(key)):
            return
        text, action = entry
        if isinstance(action, list):
            # закрытие текущего меню ещё не обработано: вложенное открывается следующим тактом
            slint.Timer.single_shot(timedelta(0), lambda: self._on_submenu(action, text))
        else:
            action()

    def _on_submenu(self, items: list[MenuItem], title: str) -> None:
        self.show(items, title, None, None)

    def _on_searched(self, query: str) -> None:
        if self._search:
            self._win.ui.Menu.items = slint.ListModel(self._entries(self._search(query)))
