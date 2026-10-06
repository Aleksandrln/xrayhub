"""Меню группы — одно для обычной и автогруппы (временной): пункты по её состоянию, удаление — корзиной в шапке."""
from __future__ import annotations

from typing import TYPE_CHECKING

from app.state.models import Group
from common.parser.models import Server
from gui.kit.menu import Item
from gui.kit.texts import T
from gui.kit.theme import plural
from gui.present import apps_text, group_title
from .app_menu import AppMenu
from .port import PortEdit
from .shared import copy_item, group_items, menu_head, promoted, undo_auto

if TYPE_CHECKING:
    from gui.window import MainWindow


class GroupMenu:
    def __init__(self, win: MainWindow, port: PortEdit) -> None:
        self._win = win
        self._port = port
        self._apps = AppMenu(win)

    def open(self, g: Group) -> None:
        """Серверы: у автогруппы — смена сервера всем приложениям и «Объединить с ▸», у обычной — закрепление
        и самый быстрый. Затем адрес, порт, имя («Переименовать» и «Оставить группу» делают автогруппу обычной),
        приложения."""
        ctrl = self._win.ctrl
        store = ctrl.store
        n, auto = len(store.rules.of(g)), g.auto
        servers = len(g.refs)
        kind = T.groups.head_auto if auto else \
            plural(servers, T.groups.servers_one, T.groups.servers_few, T.groups.servers_many).format(n=servers)
        merge = group_items(ctrl, g.id, lambda x: self._on_merge(g, x)) if auto else []
        self._win.menu([
            auto and Item(T.groups.change_server, lambda: self._on_server_panel(g), "swap",
                          T.groups.for_all.format(n=n), panel=True),
            not auto and Item(T.groups.menu_pin, lambda: self._on_pin_panel(g), "pin", panel=True),
            Item(T.section.check_ping, lambda: self._on_ping_all(g), "ping"),
            len(store.catalog.servers_of(g)) > 1 and Item(T.groups.menu_fastest, lambda: self._on_fastest(g), "fast"),
            bool(merge) and Item(T.groups.menu_merge, merge, "merge"),
            "-",
            copy_item(self._win, g),
            Item(T.groups.menu_port if g.port else T.groups.menu_set_port, lambda: self._port.on_edit(g.id),
                 "pencil", str(g.port or "")),
            Item(T.groups.menu_rename, lambda: self._on_rename(g), "rename", T.groups.make_hint if auto else ""),
            auto and Item(T.groups.menu_make, lambda: self._on_make_group(g), "pin", T.groups.make_hint),
            "-",
            Item(T.groups.menu_apps, lambda: self._on_apps(g), "apps",
                 T.groups.apps_hint.format(n=n) if n else "", page=True),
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

    def _on_rename(self, g: Group) -> None:
        self._win.dialogs.rename(g, self._on_save_name)

    def _on_save_name(self, group_id: str, name: str) -> str:
        """Новое имя автогруппы делает её обычной: тост с отменой."""
        g = self._win.ctrl.store.groups.get(group_id)
        was_auto, old = bool(g and g.auto), g.port if g else 0
        if not (err := self._win.ctrl.groups.rename(group_id, name)) and was_auto:
            promoted(self._win, g, old)
        return err

    def _on_make_group(self, g: Group) -> None:
        old = g.port
        self._win.groups.autos.deselect()
        self._win.ctrl.autos.make_group(g.id)
        promoted(self._win, g, old)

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
