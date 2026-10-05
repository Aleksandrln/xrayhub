"""Вкладка «Группы»: карточки обычных групп (порт, закреплённые серверы и свободный, трафик, время работы),
меню группы и сервера карточки."""
from __future__ import annotations

import time
from typing import TYPE_CHECKING

from app.state.models import Group, Ref
from common.parser.models import Server
from gui.kit.flags import flag
from gui.kit.menu import Item
from gui.kit.texts import T
from gui.kit.theme import ACCENT, GREY, fmt_clock, fmt_traffic, ping_text, plain, plural, split_flag
from gui.kit.ui import Rows
from gui.present import apps_text, group_status, group_title, source_title
from .app_menu import AppMenu
from .port import PortEdit
from .shared import base_row, copy_item, menu_head

if TYPE_CHECKING:
    from gui.window import MainWindow


class Cards:
    def __init__(self, win: MainWindow, port: PortEdit) -> None:
        self._win = win
        self._port = port
        self._apps = AppMenu(win)
        self._rows = Rows()
        g = win.ui.Groups
        g.cards = self._rows
        win.bind(g, add=self._on_add, select=self._on_select, slot_pick=self._on_slot_pick, slot_pin=self._on_slot_pin,
                 slot_menu=self._on_slot_menu)

    def show(self, groups: list[Group], since: dict[str, float]) -> None:
        """since — id группы → time.monotonic() перехода в «работает»."""
        self._rows.show([self._card(g, since) for g in groups])

    def _card(self, g: Group, since: dict[str, float]) -> dict:
        ctrl, store = self._win.ctrl, self._win.ctrl.store
        status, tone = group_status(ctrl, g)
        row = base_row(g, tone)
        found = store.catalog.locate(g)
        stats = ctrl.ports.stats.get(g.port) if row["live"] else None
        return row | self._port.fields(g) | {
            "dim": not g.port, "selected": store.selected_group() is g, "status": status, "status_tone": tone,
            "timer": fmt_clock(time.monotonic() - since[g.id] if g.id in since else 0),
            "timer_tone": ACCENT if row["live"] else GREY,
            "listen": f"{store.settings.listen}:", "has_port": bool(g.port),
            "traffic": fmt_traffic(stats["up"], stats["down"]) if stats else "",
            "pinned_title": T.groups.pinned.format(n=len(g.pinned)),
            "pinned": [self._slot(g, r, found) for r in g.pinned],
            "has_free": g.free is not None,
            "free": self._slot(g, g.free, found) if g.free else self._slot(g, Ref("", ""), {}),
        }

    def _slot(self, g: Group, ref: Ref, found: dict[str, Server]) -> dict:
        ctrl = self._win.ctrl
        srv = found.get(ref.server_id)
        cc, name = split_flag(srv.name if srv else ref.name)
        ping, ping_tone = ping_text(ctrl.pings.ms.get(srv.id, False) if srv else False)
        return {"key": ref.server_id, "name": name or ref.name, "missing": srv is None and bool(ref.server_id),
                "detail": source_title(ctrl, ref.sub_id) if srv else T.groups.missing, "flag": flag(cc),
                "ping": ping, "ping_tone": ping_tone, "working": bool(g.working) and g.working == ref.server_id}

    def menu(self, g: Group) -> None:
        """Серверы, адрес и имя, приложения; удаление — корзиной в шапке."""
        ctrl = self._win.ctrl
        n, apps = len(g.refs), len(ctrl.store.rules.apps_of(g.id))
        servers = plural(n, T.groups.servers_one, T.groups.servers_few, T.groups.servers_many).format(n=n)
        self._win.menu([
            Item(T.groups.menu_pin, lambda: self._on_pin_panel(g), "pin", panel=True),
            Item(T.section.check_ping, lambda: self._on_ping_all(g), "ping"),
            len(ctrl.store.catalog.servers_of(g)) > 1
            and Item(T.groups.menu_fastest, lambda: self._on_fastest(g), "fast"),
            "-",
            copy_item(self._win, g),
            Item(T.groups.menu_port if g.port else T.groups.menu_set_port, lambda: self._port.on_edit(g.id),
                 "pencil", str(g.port or "")),
            Item(T.groups.menu_rename, lambda: self._on_rename(g), "rename"),
            "-",
            Item(T.groups.menu_apps, lambda: self._on_apps(g), "apps",
                 T.groups.apps_hint.format(n=apps) if apps else "", page=True),
        ], head=menu_head(ctrl, g, servers, apps_text(apps) if apps else "", on_delete=lambda: self._on_delete(g)))

    def _ref(self, group_id: str, server_id: str) -> tuple[Group, Ref] | None:
        g = self._win.ctrl.store.groups.get(group_id)
        ref = next((r for r in g.refs if r.server_id == server_id), None) if g else None
        return (g, ref) if ref else None

    # --- обработчики ---

    def _on_add(self) -> None:
        self._win.ctrl.groups.add(T.groups.default_name)

    def _on_select(self, group_id: str) -> None:
        self._win.ctrl.groups.select(group_id)
        self._win.servers.refresh_groups()
        self._win.groups.refresh()

    def _on_slot_pick(self, group_id: str, server_id: str) -> None:
        if server_id:
            self._win.ctrl.groups.pick(group_id, server_id)

    def _on_slot_pin(self, group_id: str, server_id: str) -> None:
        """Булавка свободного закрепляет его, булавка закреплённого — открепляет."""
        if not (found := self._ref(group_id, server_id)):
            return
        g, ref = found
        if ref is g.free:
            self._win.ctrl.groups.pin(group_id)
        else:
            self._win.ctrl.groups.unpin(group_id, server_id)

    def _on_slot_menu(self, group_id: str, server_id: str) -> None:
        if not (found := self._ref(group_id, server_id)):
            return
        g, ref = found
        srv = self._win.ctrl.store.catalog.find(ref)
        self._win.menu([
            g.working != server_id and (T.groups.menu_use, lambda: self._on_slot_pick(group_id, server_id)),
            (T.hint.pin if ref is g.free else T.hint.unpin, lambda: self._on_slot_pin(group_id, server_id)),
            srv and (T.section.check_ping, lambda: self._on_ping(srv)),
            "-",
            (T.groups.menu_remove, lambda: self._on_remove(group_id, server_id)),
        ], plain(split_flag(ref.name)[1] or ref.name))

    def _on_ping(self, server: Server) -> None:
        self._win.ctrl.probe.ping([server])

    def _on_remove(self, group_id: str, server_id: str) -> None:
        self._win.ctrl.groups.remove_server(group_id, server_id)

    def _on_ping_all(self, g: Group) -> None:
        self._win.ctrl.probe.ping_group(g)

    def _on_fastest(self, g: Group) -> None:
        self._win.ctrl.probe.fastest(g.id)

    def _on_pin_panel(self, g: Group) -> None:
        self._win.dialogs.pin_server(g, lambda s: self._on_pin_server(g, s))

    def _on_pin_server(self, g: Group, server: Server) -> None:
        self._win.ctrl.groups.add_pinned(g.id, server)

    def _on_rename(self, g: Group) -> None:
        self._win.dialogs.rename(g, self._on_save_name)

    def _on_save_name(self, group_id: str, name: str) -> str:
        return self._win.ctrl.groups.rename(group_id, name)

    def _on_apps(self, g: Group) -> None:
        self._apps.open(g)

    def _on_delete(self, g: Group) -> None:
        port = T.groups.delete_port.format(port=g.port) if g.port else ""
        apps = self._win.ctrl.store.rules.apps_of(g.id)
        text = T.groups.delete_apps.format(apps=", ".join(apps)) if apps else T.groups.delete_no_apps
        self._win.confirm(T.groups.delete_title.format(name=group_title(g)), port + text,
                          lambda: self._on_delete_confirmed(g))

    def _on_delete_confirmed(self, g: Group) -> None:
        self._win.ctrl.groups.remove(g.id)
