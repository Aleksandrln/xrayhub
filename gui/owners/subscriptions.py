"""Владелец экрана «Подписки» (макет gui/layout/subscriptions.py) и подписчик диалогов подписки и ссылок."""
from __future__ import annotations

from dataclasses import dataclass
from tkinter import messagebox
from types import SimpleNamespace
from typing import TYPE_CHECKING

from app.models import Subscription
from common.parser.models import Server
from gui.kit.texts import T
from gui.kit.theme import split_flag
from gui.present import TONES, group_status, source_title

if TYPE_CHECKING:
    from .window import MainWindow


@dataclass
class SubsUi:
    query: str = ""


def _filtered(servers: list[Server], query: str) -> list[Server]:
    q = query.strip().lower()
    return [s for s in servers if q in s.name.lower()] if q else servers


class SubscriptionsView:
    def __init__(self, win: MainWindow) -> None:
        self._win = win
        self._ctrl = win.ctrl

    def _server(self, sub_id: str, server_id: str) -> Server | None:
        return next((s for s in self._ctrl.store.servers.get(sub_id, []) if s.id == server_id), None)

    # --- данные ---

    def get_sections(self) -> SimpleNamespace:
        """Секции подписок. Активный сервер — рабочий в выбранной группе (Store.selected_group)."""
        ctrl, store = self._ctrl, self._ctrl.store
        selected = store.selected_group()
        chosen = store.resolve(selected) if selected else None
        ports: dict[str, list[int]] = {}
        for b in sorted(store.bindings, key=lambda b: b.port):
            if b.enabled and (srv := ctrl.server_of(b)):
                ports.setdefault(srv.id, []).append(b.port)
        members = {g.id: {s.id for s in store.servers_of(g)} for g in store.groups}
        ctx = SimpleNamespace(selected=selected, chosen=chosen, ports=ports, members=members)
        return SimpleNamespace(sections=[self._section(sid, ctx) for sid in store.sources()])

    def _section(self, sub_id: str, ctx: SimpleNamespace) -> SimpleNamespace:
        store = self._ctrl.store
        servers = store.servers.get(sub_id, [])
        shown = _filtered(servers, self.ui.query)
        sub = store.subscription(sub_id)
        return SimpleNamespace(
            id=sub_id, title=source_title(self._ctrl, sub_id), url=sub.url if sub else "",
            busy=sub_id in self._win.busy, collapsed=sub_id in store.collapsed, total=len(servers), shown=len(shown),
            chips=[SimpleNamespace(id=g.id, name=g.name, selected=g is ctx.selected,
                                   enabled=any(b.enabled for b in store.bindings_of(g.id)),
                                   tone=TONES[group_status(self._ctrl, g)[1]]) for g in store.groups_of(sub_id)],
            servers=[self._server_item(sub_id, srv, ctx) for srv in shown])

    def _server_item(self, sub_id: str, srv: Server, ctx: SimpleNamespace) -> SimpleNamespace:
        """target — имя выбранной группы, others — группы без этого сервера (подменю «Добавить в группу»),
        single — сервер в выбранной группе отдельно, а не всей подпиской."""
        store, g = self._ctrl.store, ctx.selected
        cc, name = split_flag(srv.name)
        return SimpleNamespace(
            id=srv.id, sub_id=sub_id, cc=cc, name=name or srv.name, label=srv.label, raw=srv.raw,
            is_json=srv.is_json, ping=self._ctrl.pings.ms.get(srv.id, False),
            ports="  ".join(f"⇄{p}" for p in ctx.ports.get(srv.id, [])),
            active=bool(ctx.chosen and ctx.chosen.id == srv.id), target=g.name if g else "",
            single=bool(g and store.member(g, srv)),
            others=[SimpleNamespace(id=o.id, name=o.name) for o in store.groups if srv.id not in ctx.members[o.id]])

    # --- колбэки ---

    def on_collapse(self, section: SimpleNamespace) -> None:
        self._ctrl.set_collapsed(section.id, not section.collapsed)

    def on_connect(self, server: SimpleNamespace) -> None:
        """Сервер → рабочий в выбранной группе (добавляется, если его в ней нет); групп нет — новая группа."""
        if (g := self._ctrl.store.selected_group()) and (srv := self._server(server.sub_id, server.id)):
            self._ctrl.choose(g.id, srv)
        else:
            self.on_open(server)

    def on_open(self, server: SimpleNamespace) -> None:
        """Новая группа из подписки сервера, сервер — рабочий в ней."""
        self._ctrl.group_from(server.sub_id, self._server(server.sub_id, server.id))

    def on_new_group(self, section: SimpleNamespace) -> None:
        self._ctrl.group_from(section.id)

    def on_add_to(self, server: SimpleNamespace, group_id: str) -> None:
        if srv := self._server(server.sub_id, server.id):
            self._ctrl.add_to_group(group_id, srv)

    def on_remove_from(self, server: SimpleNamespace) -> None:
        if (g := self._ctrl.store.selected_group()) and (srv := self._server(server.sub_id, server.id)):
            self._ctrl.remove_from_group(g.id, srv)

    def on_ping(self, server: SimpleNamespace) -> None:
        if srv := self._server(server.sub_id, server.id):
            self._ctrl.ping([srv])

    def on_delete_server(self, server: SimpleNamespace) -> None:
        self._ctrl.remove_manual_server(server.id)

    def on_refresh(self, section: SimpleNamespace) -> None:
        self._ctrl.refresh(section.id)

    def on_ping_section(self, section: SimpleNamespace) -> None:
        self._ctrl.ping(_filtered(self._ctrl.store.servers.get(section.id, []), self.ui.query))

    def on_delete(self, section: SimpleNamespace) -> None:
        if messagebox.askyesno(T.subs.delete_title, T.subs.delete_ask.format(name=section.title),
                               parent=self.manager.root):
            self._ctrl.remove_subscription(section.id)

    def on_refresh_all(self) -> None:
        self._ctrl.refresh_all()

    def on_ping_all(self) -> None:
        self._ctrl.ping([s for lst in self._ctrl.store.servers.values() for s in _filtered(lst, self.ui.query)])

    # --- подписки: states.SubForm, states.LinksForm ---

    def on_sub_form_new(self, sub: Subscription, _item: None) -> None:
        self._ctrl.add_subscription(sub)

    def on_sub_form_edit(self, sub: Subscription, _section: SimpleNamespace) -> None:
        self._ctrl.update_subscription(sub)

    def on_links_form_add(self, text: str, _item: object) -> str:
        """Ничего не добавлено — текст ошибки в диалоге."""
        return "" if self._ctrl.add_manual(text) else T.links_dialog.nothing
