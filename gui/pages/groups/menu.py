"""Меню группы: пункты по её состоянию, удаление — корзиной в шапке."""
from __future__ import annotations

from typing import TYPE_CHECKING

from app.state.models import Group
from common.parser.models import Server
from gui.kit.menu import Item, MenuHead
from common.texts import T, plural
from gui.present import apps_text, group_status, group_title
from .edit import FieldEdit
from .shared import address, proxy_url

if TYPE_CHECKING:
    from gui.window import MainWindow
    from .apps import Apps


class GroupMenu:
    def __init__(self, win: MainWindow, edit: FieldEdit, apps: Apps) -> None:
        self._win = win
        self._edit = edit
        self._apps = apps

    def open(self, g: Group) -> None:
        """Серверы: закрепление и самый быстрый (у заблокированной их нет), IP — у работающей группы; затем адрес,
        порт; «Выше» и «Ниже»; приложения."""
        ctrl = self._win.ctrl
        store = ctrl.store
        n, servers = len(store.rules.of(g)), len(g.refs)
        kind = plural(servers, T.groups.servers_one, T.groups.servers_few, T.groups.servers_many).format(n=servers)
        up, down = store.groups.near(g)
        edit = not g.locked
        status, tone = group_status(ctrl, g)
        detail = " · ".join(x for x in (address(g), kind, apps_text(n) if n else "") if x)
        self._win.menu([
            edit and Item(T.groups.menu_pin, lambda: self._on_pin_panel(g), "pin", panel=True),
            Item(T.section.check_ping, lambda: self._on_ping_all(g), "ping"),
            ctrl.ports.group_up(g) and Item(T.groups.menu_ip, lambda: self._on_exit_ip(g), "globe"),
            edit and len(store.catalog.servers_of(g)) > 1
            and Item(T.groups.menu_fastest, lambda: self._on_fastest(g), "fast"),
            "-",
            self._copy_item(g),
            Item(T.groups.menu_port if g.port else T.groups.menu_set_port, lambda: self._edit.on_edit(g.id, "port"),
                 "pencil", str(g.port or "")),
            "-",
            up and Item(T.groups.menu_up, lambda: self._on_swap(g, up), "up"),
            down and Item(T.groups.menu_down, lambda: self._on_swap(g, down), "down"),
            (up or down) and "-",
            Item(T.groups.menu_apps, lambda: self._on_apps(g), "apps", T.groups.apps_hint.format(n=n) if n else ""),
        ], head=MenuHead(group_title(g), status, tone, detail, lambda: self._on_delete(g), T.groups.menu_delete))

    def _copy_item(self, g: Group) -> Item | None:
        """«Копировать адрес ▸»: socks5 и http."""
        if not g.port:
            return None
        addr, win = address(g), self._win
        socks, http = proxy_url(win.ctrl, g, "socks5"), proxy_url(win.ctrl, g, "http")
        return Item(T.groups.menu_copy_addr, [
            Item(T.groups.copy_socks.format(addr=addr), lambda: win.on_copy(socks), mono=True),
            Item(T.groups.copy_http.format(addr=addr), lambda: win.on_copy(http), mono=True),
        ], "copy")

    # --- обработчики ---

    def _on_apps(self, g: Group) -> None:
        self._apps.on_add(g.id)

    def _on_pin_panel(self, g: Group) -> None:
        self._win.dialogs.pin_server(g, lambda s: self._on_pin_server(g, s))

    def _on_pin_server(self, g: Group, server: Server) -> None:
        self._win.ctrl.groups.add_pinned(g.id, server)

    def _on_ping_all(self, g: Group) -> None:
        self._win.ctrl.probe.ping_group(g)

    def _on_exit_ip(self, g: Group) -> None:
        self._win.ctrl.probe.exit_ip(g)

    def _on_fastest(self, g: Group) -> None:
        self._win.ctrl.probe.fastest(g.id)

    def _on_swap(self, g: Group, other: Group) -> None:
        self._win.ctrl.groups.swap(g.id, other.id)

    def _on_delete(self, g: Group) -> None:
        port = T.groups.delete_port.format(port=g.port) if g.port else ""
        apps = self._win.ctrl.store.rules.apps_of(g.id)
        text = T.groups.delete_apps.format(apps=", ".join(apps)) if apps else T.groups.delete_no_apps
        self._win.confirm(T.groups.delete_title.format(name=group_title(g)), port + text,
                          lambda: self._on_delete_confirmed(g))

    def _on_delete_confirmed(self, g: Group) -> None:
        self._win.ctrl.groups.remove(g.id)
