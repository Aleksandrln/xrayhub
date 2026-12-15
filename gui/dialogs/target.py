"""Окно цели правила («Через», «Действие» окна правила) поверх страницы или диалога: группы, «Новая группа…» —
панель серверов рядом, «Напрямую», «Блокировать». Выбор закрывает окно."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from app.state.models import GROUP
from common.parser.models import Server
from engine.routing.plan import BLOCK, DIRECT
from gui.kit.menu import Item, ItemList, Label, MenuItem
from common.texts import T
from gui.kit.theme import GREY
from gui.present import action_name
from gui.rows import group_entry, new_group_item
from .servers import ServerPanel

if TYPE_CHECKING:
    from gui.window import MainWindow


class TargetDialog:
    def __init__(self, win: MainWindow, panel: ServerPanel) -> None:
        self._win = win
        self._g = win.ui.Dialogs
        self._panel = panel
        self._list = ItemList(self._g, "target_")
        win.bind(self._g, target_picked=self._list.on_pick)

    def open(self, title: str, current: tuple[str, str], on_group: Callable[[str], None],
             on_server: Callable[[Server], None], on_action: Callable[[str], None]) -> None:
        """current — (действие, id группы), см. rows.rule_choice; on_server — сервер из «Новая группа…»."""
        groups = self._win.ctrl.store.groups
        items: list[MenuItem] = [
            bool(groups) and Label(T.target.groups),
            *(Item(**group_entry(self._win.ctrl, g), action=lambda g=g: self._on_pick(on_group, g.id),
                   checked=current == (GROUP, g.id)) for g in groups),
            new_group_item(lambda: self._panel.open({}, lambda s: self._on_pick(on_server, s))),
            "-",
            *(Item(action_name(a), lambda a=a: self._on_pick(on_action, a), dot=GREY, checked=current[0] == a)
              for a in (DIRECT, BLOCK)),
        ]
        self._list.show(items)
        self._g.target = title

    def _on_pick[V](self, then: Callable[[V], None], value: V) -> None:
        self._g.target = ""
        self._panel.close()
        then(value)
