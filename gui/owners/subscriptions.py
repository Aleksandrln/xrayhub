"""Владелец экрана «Подписки» (макет gui/layout/subscriptions.py) и подписчик диалогов подписки и ссылок."""
from __future__ import annotations

from dataclasses import dataclass, field
from tkinter import messagebox
from types import SimpleNamespace
from typing import TYPE_CHECKING

from app.models import Subscription
from app.store import MANUAL
from common.parser.models import Server
from gui.kit.texts import T
from gui.kit.theme import split_flag
from gui.present import group_title
from .ports import binding_item

if TYPE_CHECKING:
    from .window import MainWindow


@dataclass
class SubsUi:
    query: str = ""
    target: dict[str, str] = field(default_factory=dict)  # id группы → id выбранного порта


def _filtered(servers: list[Server], query: str) -> list[Server]:
    q = query.strip().lower()
    return [s for s in servers if q in s.name.lower()] if q else servers


class SubscriptionsView:
    def __init__(self, win: MainWindow) -> None:
        self._win = win
        self._ctrl = win.ctrl

    def _target(self, sub_id: str) -> str | None:
        """Выбранный порт группы; выбранного нет среди портов — первый."""
        ids = [b.id for b in self._ctrl.store.bindings_of(sub_id)]
        chosen = self.ui.target.get(sub_id)
        return chosen if chosen in ids else ids[0] if ids else None

    def _server(self, sub_id: str, server_id: str) -> Server | None:
        return next((s for s in self._ctrl.store.servers.get(sub_id, []) if s.id == server_id), None)

    # --- данные ---

    def get_groups(self) -> SimpleNamespace:
        return SimpleNamespace(groups=[self._group_item(sid) for sid in self._ctrl.store.groups()])

    def _group_item(self, sub_id: str) -> SimpleNamespace:
        store, pings = self._ctrl.store, self._ctrl.pings.ms
        servers = store.servers.get(sub_id, [])
        shown = _filtered(servers, self.ui.query)
        target = self._target(sub_id)
        target_b = store.binding(target) if target else None
        ports: dict[str, list[int]] = {}
        for b in store.bindings_of(sub_id):
            if b.enabled and (srv := store.resolve(b)):
                ports.setdefault(srv.id, []).append(b.port)
        sub = store.subscription(sub_id)
        return SimpleNamespace(
            id=sub_id, title=group_title(self._ctrl, sub_id), url=sub.url if sub else "",
            busy=sub_id in self._win.busy, collapsed=sub_id in store.collapsed, total=len(servers), shown=len(shown),
            target_port=target_b.port if target_b else None,
            chips=[SimpleNamespace(**vars(binding_item(self._ctrl, b)), sub_id=sub_id, selected=b.id == target)
                   for b in store.bindings_of(sub_id)],
            servers=[SimpleNamespace(
                id=s.id, sub_id=sub_id, cc=split_flag(s.name)[0] or "•", name=split_flag(s.name)[1] or s.name,
                label=s.label, raw=s.raw, is_json=s.is_json, ping=pings.get(s.id, False),
                ports="  ".join(f"⇄{p}" for p in ports.get(s.id, [])),
                active=bool(target_b and target_b.server_id == s.id)) for s in shown])

    # --- колбэки ---

    def on_collapse(self, group: SimpleNamespace) -> None:
        self._ctrl.set_collapsed(group.id, not group.collapsed)

    def on_select_target(self, chip: SimpleNamespace) -> None:
        self.ui.target[chip.sub_id] = chip.id

    def on_connect(self, sub_id: str, server_id: str) -> None:
        """Сервер → выбранный порт группы; портов нет — новый порт."""
        if (target := self._target(sub_id)) and (server := self._server(sub_id, server_id)):
            self._ctrl.assign(target, server)
        else:
            self.on_add_port(sub_id, server_id)

    def on_add_port(self, sub_id: str, server_id: str | None = None) -> None:
        server = self._server(sub_id, server_id) if server_id else None
        self.ui.target[sub_id] = self._ctrl.add_binding(sub_id, server).id

    def on_ping(self, server: SimpleNamespace) -> None:
        if srv := self._server(server.sub_id, server.id):
            self._ctrl.ping([srv])

    def on_delete_server(self, server: SimpleNamespace) -> None:
        self._ctrl.remove_manual_server(server.id)

    def on_refresh(self, group: SimpleNamespace) -> None:
        self._ctrl.refresh(group.id)

    def on_ping_group(self, group: SimpleNamespace) -> None:
        self._ctrl.ping(_filtered(self._ctrl.store.servers.get(group.id, []), self.ui.query))

    def on_delete(self, group: SimpleNamespace) -> None:
        if messagebox.askyesno(T.subs.delete_title, T.subs.delete_ask.format(name=group.title),
                               parent=self.manager.root):
            self._ctrl.remove_subscription(group.id)

    def on_refresh_all(self) -> None:
        self._ctrl.refresh_all()

    def on_ping_all(self) -> None:
        self._ctrl.ping([s for lst in self._ctrl.store.servers.values() for s in _filtered(lst, self.ui.query)])

    # --- подписки: states.SubForm, states.LinksForm ---

    def on_sub_form_new(self, sub: Subscription, _item: None) -> None:
        self._ctrl.add_subscription(sub)

    def on_sub_form_edit(self, sub: Subscription, _group_item: SimpleNamespace) -> None:
        self._ctrl.update_subscription(sub)

    def on_links_form_add(self, text: str, _item: object) -> str:
        """Ничего не добавлено — текст ошибки в диалоге."""
        return "" if self._ctrl.add_manual(text) else T.links_dialog.nothing
