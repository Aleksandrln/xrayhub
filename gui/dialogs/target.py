"""Диалог «Через»: куда идёт приложение или «Все остальные» — группа, отдельный сервер (его автогруппа), напрямую
или блок; у группы — что делать, если её порт остановлен."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from app.state.models import AUTO_GROUP, GROUP, OTHERS, Rule
from common.parser.models import Server
from engine.singconf import BLOCK, DIRECT
from gui.kit.menu import Item, ItemList, Label, MenuItem
from gui.kit.texts import T
from gui.kit.theme import GREEN, GREY, RED, split_flag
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
        """Без поиска: группы, серверы автогрупп, _FAST_TARGETS быстрых по пингу и «Все серверы…» (панель по
        подпискам); с поиском — все подходящие серверы. Цель — группа: внизу «Если порт остановлен» (щелчок
        переключает «Блокировать» и «Напрямую», окно остаётся открытым)."""
        ctrl, store, r = self._win.ctrl, self._win.ctrl.store, self._rule
        q = query.strip().lower()
        current = store.groups.get(r.group_id) if r.action == GROUP else None
        items: list[MenuItem] = []

        groups = [g for g in store.groups.manual() if not q or q in group_title(g).lower()]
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

        autos = [(g, srv) for g in store.groups.auto() if (srv := store.catalog.resolve(g))]
        taken = {(srv.source, srv.id) for _, srv in autos}
        if q:
            extra = [s for sid in store.catalog.sources() for s in store.catalog.servers.get(sid, [])
                     if q in s.name.lower() and (s.source, s.id) not in taken]
        else:
            extra = fastest(ctrl, _FAST_TARGETS, lambda s: (s.source, s.id) in taken)
        autos = [(g, srv) for g, srv in autos if not q or q in srv.name.lower()]
        if autos or extra or not q:
            items.append(Label(T.target.server))
        for g, srv in autos:
            others = [rule_title(x) for x in store.rules.of(g) if x.id != r.id]
            note = T.target.auto_note.format(port=g.port, apps=", ".join(others)) if others else \
                T.target.auto_only.format(port=g.port)
            if g is current and others:
                note = T.target.auto_more.format(port=g.port, apps=", ".join(others))
            items.append(Item(**server_entry(ctrl, srv, note), checked=g is current,
                              action=lambda srv=srv: self._on_server(srv)))
        items += [Item(**server_entry(ctrl, srv, source_title(ctrl, srv.source)),
                       action=lambda srv=srv: self._on_server(srv)) for srv in extra]
        if not q:
            items.append(Item(T.target.all_servers, self._on_all_servers, "server", panel=True))
        return items + [
            "-",
            Item(action_name(DIRECT), lambda: self._on_action(DIRECT), dot=GREY, checked=r.action == DIRECT),
            Item(action_name(BLOCK), lambda: self._on_action(BLOCK), dot=RED, checked=r.action == BLOCK),
            r.action == GROUP and "-",
            r.action == GROUP and Item(T.rule_dialog.on_port_down, self._on_port_down, "power",
                                       action_name(r.on_port_down)),
        ]

    # --- обработчики ---

    def _on_all_servers(self) -> None:
        """Панель у «Все серверы…»; сервер автогруппы правила отмечен."""
        store = self._win.ctrl.store
        current = store.groups.get(self._rule.group_id) if self._rule.action == GROUP else None
        working = store.catalog.resolve(current) if current and current.kind == AUTO_GROUP else None
        self._panel.open({(working.source, working.id): {"checked": True}} if working else {}, self._on_server)

    def _on_port_down(self) -> None:
        r = self._rule
        self._win.ctrl.rules.set_on_port_down(r.id, DIRECT if r.on_port_down == BLOCK else BLOCK)
        self._list.refresh()

    def _on_group(self, group_id: str) -> None:
        self._layer.close()
        self._group(self._rule.id, group_id)

    def _on_server(self, server: Server) -> None:
        self._layer.close()
        self._server(self._rule.id, server)

    def _on_action(self, action: str) -> None:
        self._layer.close()
        self._action(self._rule.id, action)
