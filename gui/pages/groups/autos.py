"""Вкладка «Автогруппы»: строки автогрупп (сервер, состояние и адрес, приложения), выбранная автогруппа — цель клика
по списку серверов, смена сервера, меню автогруппы и «Объединить с ▸»."""
from __future__ import annotations

import time
from typing import TYPE_CHECKING

from app.state.models import OTHERS, Group, Ref, Rule
from common.parser.models import Server
from gui.kit.flags import flag
from gui.kit.menu import Item, Label
from gui.kit.texts import T
from gui.kit.theme import RED, app_hue, fmt_speed, ping_text, plural, split_flag
from gui.kit.ui import Rows
from gui.present import ago, apps_text, group_title, rule_speeds, rule_title, source_title
from .app_menu import AppMenu
from .port import PortEdit
from .shared import (LOOPBACK, address, auto_entry, base_row, copy_item, group_entry, menu_head, promoted, row_status,
                     undo_auto)

if TYPE_CHECKING:
    from gui.window import MainWindow


def _app(r: Rule, speeds: dict[str, float], checked: bool) -> dict:
    """Чип приложения; «Все остальные» — со звёздочкой, как на странице «Правила»."""
    title = rule_title(r)
    return {"key": r.id, "name": title, "letter": "*" if r.id == OTHERS else title[:1].upper(), "hue": app_hue(title),
            "traffic": T.groups.down.format(speed=fmt_speed(speeds[r.id])) if r.id in speeds
            else T.groups.no_traffic, "checked": checked}


class Autos:
    def __init__(self, win: MainWindow, port: PortEdit) -> None:
        self._win = win
        self._port = port
        self._apps = AppMenu(win)
        self._rows = Rows()
        self._selected = ""  # id выбранной автогруппы
        self._open = ""  # id раскрытой: раскрыта только выбранная
        g = win.ui.Groups
        g.autos = self._rows
        win.bind(g, toggle=self._on_toggle, change_server=self._on_change_server)

    def show(self, groups: list[Group], picked: set[str] | None) -> None:
        """picked — режим выбора: все строки раскрыты, у приложений флажки."""
        speeds = rule_speeds(self._win.ctrl)
        self._rows.show([self._auto_row(g, speeds, picked) for g in groups])

    def _auto_row(self, g: Group, speeds: dict[str, float], picked: set[str] | None) -> dict:
        """Сервера нет в подписке — красная строка, вместо адреса — когда обновлялась подписка, справа — «Сменить
        сервер»."""
        ctrl, store = self._win.ctrl, self._win.ctrl.store
        status, tone = row_status(ctrl, g)
        row = base_row(g, tone)
        srv = store.catalog.resolve(g)
        ref = g.pinned[0] if g.pinned else Ref("", "", "", g.name)
        cc, name = split_flag(srv.name if srv else ref.name)
        missing = srv is None
        source = source_title(ctrl, ref.sub_id)
        if missing and (sub := store.catalog.subscription(ref.sub_id)) and sub.updated:
            source = T.groups.sub_updated.format(sub=source, ago=ago(time.time() - sub.updated))
        ping, ping_tone = ping_text(ctrl.pings.ms.get(srv.id, False) if srv else False)
        apps = [_app(r, speeds, r.id in (picked or ())) for r in store.rules.of(g)]
        stats = ctrl.ports.stats.get(g.port) if row["live"] else None
        return row | self._port.fields(g) | {
            "name": name or ref.name, "flag": flag(cc), "has_flag": bool(cc), "missing": missing,
            "power_tone": RED if missing else row["power_tone"],
            "selected": g.id == self._selected, "expanded": g.id == self._open or picked is not None,
            "status": status, "status_tone": tone, "source": source, "listen": f"{LOOPBACK}:",
            "address": address(g), "ping": ping, "ping_tone": ping_tone,
            "chips": apps[:2], "apps": apps, "more": T.groups.more.format(n=len(apps) - 2) if len(apps) > 2 else "",
            "traffic": T.groups.down.format(speed=fmt_speed(stats["down"])) if stats else "",
            "drop": T.groups.drop_to.format(server=name or ref.name), "drop_port": f":{g.port}",
        }

    def target(self) -> Group | None:
        """Выбранная автогруппа на открытой вкладке «Автогруппы»: клик по списку серверов меняет её сервер."""
        g = self._win.ctrl.store.groups.get(self._selected)
        return g if g and g.auto and self._win.ui.Groups.tab == "auto" else None

    def connect(self, server: Server) -> None:
        if g := self.target():
            self._on_server(g.id, server)

    def reset(self) -> None:
        self._selected = self._open = ""

    def menu(self, g: Group) -> None:
        ctrl = self._win.ctrl
        store = ctrl.store
        n, apps = len(store.rules.of(g)), len(store.rules.apps_of(g.id))
        autos = [x for x in store.groups.auto() if x is not g]
        merge = [Label(T.groups.merge_autos)] if autos else []
        merge += [Item(**auto_entry(ctrl, x, False), action=lambda x=x: self._on_merge_auto(g, x)) for x in autos]
        if store.groups.manual():
            merge += ["-", Label(T.groups.merge_groups)]
        merge += [Item(**group_entry(ctrl, x, True), action=lambda x=x: self._on_merge_group(g, x))
                  for x in store.groups.manual()]
        self._win.menu([
            Item(T.section.check_ping, lambda: self._on_ping_all(g), "ping"),
            Item(T.groups.change_server, lambda: self._on_server_panel(g), "swap", T.groups.for_all.format(n=n),
                 panel=True),
            Item(T.groups.menu_merge, merge, "merge"),
            "-",
            copy_item(self._win, g),
            Item(T.groups.menu_port, lambda: self._port.on_edit(g.id), "pencil", str(g.port or "")),
            Item(T.groups.menu_make, lambda: self._on_make_group(g), "pin"),
            "-",
            Item(T.groups.menu_apps, lambda: self._on_apps(g), "apps",
                 T.groups.apps_hint.format(n=apps) if apps else "", page=True),
        ], head=menu_head(ctrl, g, T.groups.head_auto, apps_text(n), on_delete=lambda: self._on_delete(g)))

    # --- обработчики ---

    def _on_apps(self, g: Group) -> None:
        self._apps.open(g)

    def _on_toggle(self, group_id: str) -> None:
        """Щелчок по строке, «ещё N», «свернуть»: другая автогруппа становится выбранной и раскрытой, выбранная
        раскрывается или сворачивается, выбор остаётся."""
        if self._open == group_id:
            self._open = ""
        else:
            self._selected = self._open = group_id
        self._win.servers.refresh_groups()
        self._win.groups.refresh()

    def _on_change_server(self, group_id: str) -> None:
        """Выбор сервера под кнопкой строки: место панели задала разметка (Dialogs.server-*)."""
        if g := self._win.ctrl.store.groups.get(group_id):
            self._on_server_panel(g)

    def _on_server_panel(self, g: Group) -> None:
        self._win.dialogs.auto_server(g, lambda s: self._on_server(g.id, s), True)

    def _on_server(self, group_id: str, server: Server) -> None:
        """Тост: «старый → новый» или «Объединено с …», у обоих «Вернуть»."""
        ctrl = self._win.ctrl
        old = group_title(g) if (g := ctrl.store.groups.get(group_id)) else ""
        if not (change := ctrl.autos.set_server(group_id, server)):
            return
        new = split_flag(server.name)[1] or server.name
        if ctrl.store.groups.get(group_id):
            text = T.groups.server_changed.format(old=old, new=new)
        else:
            twin = ctrl.store.auto_group(server)
            text = T.groups.merged.format(name=new, port=twin.port)
            if self._selected == group_id:
                self._selected = twin.id
            if self._open == group_id:
                self._open = twin.id
        undo_auto(self._win, text, change)

    def _on_ping_all(self, g: Group) -> None:
        self._win.ctrl.probe.ping_group(g)

    def _on_make_group(self, g: Group) -> None:
        """Новая группа выбрана и видна на вкладке «Группы»."""
        old = g.port
        self._win.groups.on_show_tab("groups")
        self._win.ctrl.autos.make_group(g.id)
        promoted(self._win, g, old)

    def _on_merge_auto(self, source: Group, target: Group) -> None:
        self._win.dialogs.merge(target, source, self._on_merged)

    def _on_merged(self, keep: Group, gone: Group) -> None:
        """Все приложения — в оставшуюся автогруппу, вторая удаляется."""
        ctrl = self._win.ctrl
        if change := ctrl.autos.move_apps([r.id for r in ctrl.store.rules.of(gone)], keep.id):
            undo_auto(self._win, T.groups.merged_with.format(gone=group_title(gone), keep=group_title(keep)), change)

    def _on_merge_group(self, auto: Group, group: Group) -> None:
        """Сразу: все правила — на группу, автогруппа удаляется, группа не меняется."""
        ctrl = self._win.ctrl
        if change := ctrl.autos.move_apps([r.id for r in ctrl.store.rules.of(auto)], group.id):
            undo_auto(self._win, T.groups.moved.format(what=group_title(auto), target=group_title(group)), change)

    def _on_delete(self, g: Group) -> None:
        n = len(self._win.ctrl.store.rules.of(g))
        port = T.groups.delete_port.format(port=g.port) if g.port else ""
        apps = plural(n, T.groups.of_app, T.groups.of_apps, T.groups.of_apps)
        self._win.confirm(T.groups.delete_auto_title.format(name=group_title(g)),
                          port + T.groups.delete_auto_apps.format(n=n, apps=apps), lambda: self._on_delete_confirmed(g))

    def _on_delete_confirmed(self, g: Group) -> None:
        self._win.ctrl.groups.remove(g.id)
