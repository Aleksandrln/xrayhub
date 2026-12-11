"""Диалог «Через»: куда идёт приложение или «Все остальные» — группа, сервер (группа только этого сервера,
Apps.move_to_server), напрямую или блок."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from app.state.models import GROUP, OTHERS, Rule
from common.parser.models import Server
from engine.routing.plan import BLOCK, DIRECT
from gui.kit.menu import Item, ItemList, Label, MenuItem
from common.texts import T
from gui.kit.theme import GREEN, GREY, split_flag
from gui.present import action_name, group_title, rule_title, source_title
from .rows import fastest, server_entry
from .servers import ServerPanel

if TYPE_CHECKING:
    from gui.window import MainWindow
    from .layer import Dialogs

_FAST_TARGETS = 3  # быстрых по пингу серверов без поиска


def _ignore(*_args: object) -> None:
    pass


class TargetDialog:
    def __init__(self, win: MainWindow, layer: Dialogs, panel: ServerPanel) -> None:
        self._win = win
        self._g = win.ui.Dialogs
        self._layer = layer
        self._panel = panel
        self._list = ItemList(self._g, "target_")
        self._rule = Rule()
        self._group: Callable[[str, str], None] = _ignore
        self._server: Callable[[str, Server], None] = _ignore
        self._action: Callable[[str, str], None] = _ignore
        win.bind(self._g, target_picked=self._list.on_pick, target_searched=self._list.on_search)

    def open(self, rule: Rule, on_group: Callable[[str, str], None], on_server: Callable[[str, Server], None],
             on_action: Callable[[str, str], None]) -> None:
        self._rule = rule
        self._group, self._server, self._action = on_group, on_server, on_action
        self._list.show(self._items)
        title = T.target.title_others if rule.id == OTHERS else T.target.title.format(app=rule_title(rule))
        self._layer.open("target", title, "", self._layer.close)

    def _items(self, query: str) -> list[MenuItem]:
        """Без поиска: группы, _FAST_TARGETS быстрых по пингу серверов и «Новая группа…» (панель серверов по подпискам);
        с поиском — группы по имени и серверам и подходящие серверы. Серверы групп только из них не повторяются."""
        ctrl, store, r = self._win.ctrl, self._win.ctrl.store, self._rule
        q = query.strip().lower()
        current = store.groups.get(r.group_id) if r.action == GROUP else None
        items: list[MenuItem] = []

        groups = [g for g in store.groups if not q or q in group_title(g).lower()
                  or any(q in s.name.lower() for s in store.catalog.servers_of(g))]
        if groups:
            items.append(Label(T.target.groups))
        for g in groups:
            srv = store.catalog.resolve(g)
            detail = split_flag(srv.name)[1] if srv else T.status.empty
            if not g.enabled:
                detail = f"{detail} · {T.status.off}"
            items.append(Item(group_title(g), lambda g=g: self._on_group(g.id), detail=detail,
                              right=f":{g.port}" if g.port else "", right_tone=GREY,
                              dot=GREEN if ctrl.ports.group_up(g) else GREY, checked=g is current))

        taken = {(g.refs[0].sub_id, g.refs[0].server_id) for g in store.groups if len(g.refs) == 1}
        if q:
            extra = [s for sid in store.catalog.sources() for s in store.catalog.servers_in(sid)
                     if q in s.name.lower() and (s.source, s.id) not in taken]
        else:
            extra = fastest(ctrl, _FAST_TARGETS, lambda s: (s.source, s.id) in taken)
        if extra or not q:
            items.append(Label(T.target.server))
        items += [Item(**server_entry(ctrl, srv, source_title(ctrl, srv.source)),
                       action=lambda srv=srv: self._on_server(srv)) for srv in extra]
        if not q:
            items.append(Item(T.target.new_group, self._on_new_group, "server", panel=True))
        return items + [
            "-",
            Item(action_name(DIRECT), lambda: self._on_action(DIRECT), dot=GREY, checked=r.action == DIRECT),
            Item(action_name(BLOCK), lambda: self._on_action(BLOCK), dot=GREY, checked=r.action == BLOCK),
        ]

    # --- обработчики ---

    def _on_new_group(self) -> None:
        """Панель серверов у «Новая группа…»: выбранный сервер — группа только из него."""
        self._panel.open({}, self._on_server)

    def _on_group(self, group_id: str) -> None:
        self._layer.close()
        self._group(self._rule.id, group_id)

    def _on_server(self, server: Server) -> None:
        self._layer.close()
        self._server(self._rule.id, server)

    def _on_action(self, action: str) -> None:
        self._layer.close()
        self._action(self._rule.id, action)
