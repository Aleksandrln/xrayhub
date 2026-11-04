"""Меню группы — одно для обычной и автогруппы (временной): пункты по её состоянию, удаление — корзиной в шапке."""
from __future__ import annotations

from typing import TYPE_CHECKING

from app.state.models import Group
from common.parser.models import Server
from gui.kit.menu import Item
from common.texts import T, plural
from gui.present import apps_text, group_title
from .app_menu import AppMenu
from .edit import FieldEdit
from .shared import copy_item, group_items, menu_head, promoted, undo_auto

if TYPE_CHECKING:
    from gui.window import MainWindow


class GroupMenu:
    def __init__(self, win: MainWindow, edit: FieldEdit) -> None:
        self._win = win
        self._edit = edit
        self._apps = AppMenu(win)

    def open(self, g: Group) -> None:
        """Серверы: у автогруппы — смена сервера всем приложениям и «Объединить с ▸», у обычной — закрепление
        и самый быстрый. Затем адрес, порт, «Сделать постоянной»; «Выше» и «Ниже» — среди групп того же вида;
        приложения."""
        ctrl = self._win.ctrl
        store = ctrl.store
        n, auto = len(store.rules.of(g)), g.auto
        servers = len(g.refs)
        kind = T.groups.head_auto if auto else \
            plural(servers, T.groups.servers_one, T.groups.servers_few, T.groups.servers_many).format(n=servers)
        merge = group_items(ctrl, g.id, lambda x: self._on_merge(g, x)) if auto else []
        same = [x.id for x in store.groups if x.auto == auto]
        i = same.index(g.id)
        self._win.menu([
            auto and Item(T.groups.change_server, lambda: self._on_server_panel(g), "swap",
                          T.groups.for_all.format(n=n), panel=True),
            not auto and Item(T.groups.menu_pin, lambda: self._on_pin_panel(g), "pin", panel=True),
            Item(T.section.check_ping, lambda: self._on_ping_all(g), "ping"),
            len(store.catalog.servers_of(g)) > 1 and Item(T.groups.menu_fastest, lambda: self._on_fastest(g), "fast"),
            bool(merge) and Item(T.groups.menu_merge, merge, "merge"),
            "-",
            copy_item(self._win, g),
            Item(T.groups.menu_port if g.port else T.groups.menu_set_port, lambda: self._edit.on_edit(g.id, "port"),
                 "pencil", str(g.port or "")),
            auto and Item(T.groups.menu_make, lambda: self._on_make_group(g), "pin"),
            "-",
            i > 0 and Item(T.groups.menu_up, lambda: self._on_move(g, -1), "up"),
            i < len(same) - 1 and Item(T.groups.menu_down, lambda: self._on_move(g, 1), "down"),
            len(same) > 1 and "-",
            self._apps.item(g, T.groups.apps_hint.format(n=n) if n else ""),
        ], head=menu_head(ctrl, g, kind, apps_text(n) if n else "", on_delete=lambda: self._on_delete(g)))

    # --- обработчики ---

    def _on_server_panel(self, g: Group) -> None:
        self._win.groups.autos.server_panel(g)

    def _on_pin_panel(self, g: Group) -> None:
        self._win.dialogs.pin_server(g, lambda s: self._on_pin_server(g, s))

    def _on_pin_server(self, g: Group, server: Server) -> None:
        self._win.ctrl.groups.add_pinned(g.id, server)

    def _on_ping_all(self, g: Group) -> None:
        self._win.ctrl.probe.ping_group(g)

    def _on_fastest(self, g: Group) -> None:
        self._win.ctrl.probe.fastest(g.id)

    def _on_merge(self, source: Group, target: Group) -> None:
        """С автогруппой — диалог (какая останется), с обычной группой — сразу: все правила — на неё, автогруппа
        удаляется, группа не меняется."""
        if target.auto:
            self._win.dialogs.merge(target, source, self._on_merged)
        else:
            self._on_merged(target, source)

    def _on_merged(self, keep: Group, gone: Group) -> None:
        ctrl = self._win.ctrl
        if change := ctrl.autos.move_apps([r.id for r in ctrl.store.rules.of(gone)], keep.id):
            undo_auto(self._win, T.groups.merged_with.format(gone=group_title(gone), keep=group_title(keep)), change)

    def _on_move(self, g: Group, step: int) -> None:
        self._win.ctrl.groups.move(g.id, step)

    def _on_make_group(self, g: Group) -> None:
        old = g.port
        self._win.groups.autos.deselect()
        self._win.ctrl.autos.make_group(g.id)
        promoted(self._win, g, old)

    def _on_delete(self, g: Group) -> None:
        port = T.groups.delete_port.format(port=g.port) if g.port else ""
        apps = self._win.ctrl.store.rules.apps_of(g.id)
        text = T.groups.delete_apps.format(apps=", ".join(apps)) if apps else T.groups.delete_no_apps
        self._win.confirm(T.groups.delete_title.format(name=group_title(g)), port + text,
                          lambda: self._on_delete_confirmed(g))

    def _on_delete_confirmed(self, g: Group) -> None:
        self._win.ctrl.groups.remove(g.id)
