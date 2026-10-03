"""Диалог «Через»: куда идёт приложение — группа, отдельный сервер (его автогруппа), напрямую или блок."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import slint

from app.models import AUTO_GROUP, GROUP, Rule
from common.parser.models import Server
from engine.singconf import BLOCK, DIRECT
from gui.kit.texts import T
from gui.kit.theme import GREEN, GREY, split_flag
from gui.present import action_name, group_title, rule_title, source_title
from .rows import fastest, server_row, target_row
from .servers import ServerPanel

if TYPE_CHECKING:
    from gui.window import MainWindow
    from .layer import Dialogs

_FAST_TARGETS = 3  # быстрых по пингу серверов без поиска


class TargetDialog:
    def __init__(self, win: MainWindow, layer: Dialogs, panel: ServerPanel) -> None:
        self._win = win
        self._g = win.ui.Dialogs
        self._layer = layer
        self._panel = panel
        self._rule = Rule()
        self._handlers: dict[str, Callable] = {}  # вид цели → обработчик
        self._targets: list[tuple | None] = []   # (вид, значение) строк списка
        win.bind(self._g, target_edited=self._on_edited, target_pick=self._on_pick)

    def open(self, rule: Rule, on_group: Callable[[str, str], None], on_server: Callable[[str, Server], None],
             on_action: Callable[[str, str], None]) -> None:
        self._rule = rule
        self._handlers = {"group": on_group, "server": on_server, "action": on_action}
        self._g.target_search = ""
        self._show()
        self._layer.open("target", T.target.title.format(app=rule_title(rule)), "", self._layer.close)

    def _show(self) -> None:
        """Без поиска: группы, серверы автогрупп, _FAST_TARGETS быстрых по пингу и «Все серверы…» (меню по подпискам);
        с поиском — все подходящие серверы."""
        ctrl, store, r = self._win.ctrl, self._win.ctrl.store, self._rule
        q = self._g.target_search.strip().lower()
        current = store.group(r.group_id) if r.action == GROUP else None
        rows: list[dict] = []
        self._targets = []

        def add(action: tuple | None, row: dict) -> None:
            self._targets.append(action)
            rows.append(row)

        groups = [g for g in store.manual_groups() if not q or q in group_title(g).lower()]
        if groups:
            add(None, target_row(kind="label", title=T.target.groups))
        for g in groups:
            srv = store.resolve(g)
            detail = split_flag(srv.name)[1] if srv else T.status.empty
            if not g.enabled:
                detail = f"{detail} · {T.status.off}"
            add(("group", g.id), target_row(title=group_title(g), detail=detail, right=f":{g.port}" if g.port else "",
                                            dot_tone=GREEN if ctrl.group_up(g) else GREY, current=g is current))

        autos = [(g, srv) for g in store.auto_groups() if (srv := store.resolve(g))]
        taken = {(srv.source, srv.id) for _, srv in autos}
        if q:
            extra = [s for sid in store.sources() for s in store.servers.get(sid, [])
                     if q in s.name.lower() and (s.source, s.id) not in taken]
        else:
            extra = fastest(ctrl, _FAST_TARGETS, lambda s: (s.source, s.id) in taken)
        autos = [(g, srv) for g, srv in autos if not q or q in srv.name.lower()]
        if autos or extra or not q:
            add(None, target_row(kind="label", title=T.target.server))
        for g, srv in autos:
            others = [rule_title(x) for x in store.rules_of(g) if x.id != r.id]
            note = T.target.auto_note.format(port=g.port, apps=", ".join(others)) if others else \
                T.target.auto_only.format(port=g.port)
            if g is current and others:
                note = T.target.auto_more.format(port=g.port, apps=", ".join(others))
            add(("server", srv), server_row(ctrl, srv, note, current=g is current))
        for srv in extra:
            add(("server", srv), server_row(ctrl, srv, source_title(ctrl, srv.source)))
        if not q:
            add(("all", ""), target_row(title=T.target.all_servers, kind="more"))
        add(None, target_row(kind="sep"))
        add(("action", DIRECT), target_row(title=action_name(DIRECT), current=r.action == DIRECT))
        add(("action", BLOCK), target_row(title=action_name(BLOCK), current=r.action == BLOCK))
        self._g.target_items = slint.ListModel(rows)

    def _all_servers(self) -> None:
        """Панель у «Все серверы…»; сервер автогруппы правила отмечен."""
        store = self._win.ctrl.store
        current = store.group(self._rule.group_id) if self._rule.action == GROUP else None
        working = store.resolve(current) if current and current.kind == AUTO_GROUP else None
        self._panel.open({(working.source, working.id): {"current": True}} if working else {}, self._on_server)

    # --- обработчики ---

    def _on_edited(self, _text: str) -> None:
        self._show()

    def _on_pick(self, index: int) -> None:
        if not 0 <= index < len(self._targets) or not (action := self._targets[index]):
            return
        kind, value = action
        if kind == "all":
            self._all_servers()
            return
        self._layer.close()
        self._handlers[kind](self._rule.id, value)

    def _on_server(self, server: Server) -> None:
        self._layer.close()
        self._handlers["server"](self._rule.id, server)
