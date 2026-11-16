"""Карточки групп: порт, закреплённые серверы и свободный, трафик, время работы, приложения; меню сервера
карточки."""
from __future__ import annotations

import time
from typing import TYPE_CHECKING

from app.state.models import Group, Ref
from common.parser.models import Server
from gui.kit.flags import flag
from gui.kit.menu import Item, MenuItem
from common.texts import T
from gui.kit.theme import ACCENT, GREEN, GREY, RED, YELLOW, fmt_clock, ping_text, plain, split_flag
from gui.kit.ui import Rows
from gui.present import group_status, group_title, off_fate, source_title
from .counters import Counters, traffic_cells
from .edit import FieldEdit
from .shared import apps_row, group_entry, undo_free

if TYPE_CHECKING:
    from gui.window import MainWindow


class Cards:
    def __init__(self, win: MainWindow, edit: FieldEdit) -> None:
        self._win = win
        self._edit = edit
        self._rows = Rows()
        g = win.ui.Groups
        g.cards = self._rows
        win.bind(g, add=self._on_add, select=self._on_select, slot_pick=self._on_slot_pick, slot_pin=self._on_slot_pin,
                 slot_menu=self._on_slot_menu, slot_ping=self._on_slot_ping, ping=self._on_group_ping,
                 change_free=self._on_change_free, lock=self._on_lock)

    def show(self, groups: list[Group], counters: Counters, picked: set[str] | None, open_id: str) -> None:
        """counters — время работы и объём трафика групп; picked — режим выбора; open_id — раскрытая группа."""
        ctrl = self._win.ctrl
        fate = off_fate(ctrl)
        self._rows.show([self._card(g, counters, fate)
                         | apps_row(g, ctrl.store.rules.of(g), picked, g.id == open_id, fate) for g in groups])

    def _card(self, g: Group, counters: Counters, fate: str) -> dict:
        """traffic — скорость, пока группа работает, и объём с запуска приложения или сброса; fate — у выключенной
        группы: куда идёт трафик её приложений (present.off_fate)."""
        ctrl, store = self._win.ctrl, self._win.ctrl.store
        status, tone = group_status(ctrl, g)
        live = tone == GREEN
        found = store.catalog.found(g)
        stats = ctrl.ports.stats.get(g.port) if live else None
        up, down = counters.volume.get(g.id, (0, 0))
        return self._edit.fields(g) | {
            "id": g.id, "name": group_title(g), "live": live, "enabled": g.enabled,
            "power_tone": GREY if not g.enabled else tone if tone in (RED, YELLOW) else ACCENT,
            "port": str(g.port) if g.port else "",
            "dim": not g.port, "selected": store.selected_group() is g, "locked": g.locked,
            "status": status, "status_tone": tone, "fate": "" if g.enabled else fate,
            "timer": fmt_clock(time.monotonic() - counters.since[g.id] if g.id in counters.since else 0),
            "timer_tone": ACCENT if live else GREY,
            "listen": f"{store.settings.listen}:", "has_port": bool(g.port),
            "traffic": traffic_cells((stats["up"], stats["down"]) if stats else None, (up, down))
            if stats or up or down else [],
            "pinned_title": T.groups.pinned.format(n=len(g.pinned)),
            "pinned": [self._slot(g, r, found) for r in g.pinned],
            "free": self._slot(g, g.free, found) if g.free else self._slot(g, Ref("", "", "", T.groups.free_empty), {}),
        }

    def _slot(self, g: Group, ref: Ref, found: dict[str, Server]) -> dict:
        ctrl = self._win.ctrl
        srv = found.get(ref.server_id)
        cc, name = split_flag(srv.name if srv else ref.name)
        ping, ping_tone = ping_text(ctrl.pings.ms.get(srv.id, False) if srv else False)
        return {"key": ref.server_id, "name": name or ref.name, "missing": srv is None and bool(ref.server_id),
                "detail": source_title(ctrl, ref.sub_id) if srv else T.groups.missing if ref.server_id else "",
                "flag": flag(cc), "has_flag": bool(cc),
                "ping": ping, "ping_tone": ping_tone, "working": bool(g.working) and g.working == ref.server_id}

    def _copy_items(self, g: Group, server: Server) -> list[MenuItem]:
        """«Копировать в группу ▸»: группы, кроме g, затем серыми — с замком (значок замка), «Новая группа»,
        в конце серыми — где сервер уже есть."""
        ctrl = self._win.ctrl
        items = []
        for x in ctrl.store.groups:
            if x is g:
                continue
            entry = group_entry(ctrl, x)
            if ctrl.store.catalog.ref_of(x, server):
                rank, hint = 2, T.groups.copy_has
            elif x.locked:
                rank, hint, entry = 1, "", entry | {"dot": "", "icon": "lock"}
            else:
                rank, hint = 0, ""
            items.append((rank, Item(**entry, action=lambda x=x: self._on_copy_to(x, server), hint=hint,
                                     disabled=rank > 0)))
        items.sort(key=lambda r: r[0])
        new_group = Item(T.section.new_group, lambda: self._on_copy_new(server), "plus")
        return [*(item for rank, item in items if rank < 2), "-", new_group, "-",
                *(item for rank, item in items if rank == 2)]

    def _ref(self, group_id: str, server_id: str) -> tuple[Group, Ref] | None:
        g = self._win.ctrl.store.groups.get(group_id)
        ref = next((r for r in g.refs if r.server_id == server_id), None) if g else None
        return (g, ref) if ref else None

    # --- обработчики ---

    def _on_add(self) -> None:
        self._win.groups.clear_search()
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
        store = self._win.ctrl.store
        srv = store.catalog.find(ref)
        edit = not g.locked
        self._win.menu([
            edit and g.working != server_id and (T.groups.menu_use, lambda: self._on_slot_pick(group_id, server_id)),
            edit and (T.hint.pin if ref is g.free else T.hint.unpin, lambda: self._on_slot_pin(group_id, server_id)),
            srv and (T.groups.menu_copy_to, self._copy_items(g, srv)),
            srv and (T.section.check_ping, lambda: self._on_slot_ping(group_id, server_id)),
            edit and "-",
            edit and (T.groups.menu_remove, lambda: self._on_remove(group_id, server_id)),
        ], plain(split_flag(ref.name)[1] or ref.name))

    def _on_change_free(self, group_id: str) -> None:
        """Выбор свободного сервера под кнопкой карточки (место панели — Side.*)."""
        if (g := self._win.ctrl.store.groups.get(group_id)) and not g.locked:
            self._win.dialogs.free_server(g, lambda s: self._on_free(group_id, s))

    def _on_free(self, group_id: str, server: Server) -> None:
        if change := self._win.ctrl.groups.set_free(group_id, server):
            undo_free(self._win, change)

    def _on_copy_to(self, g: Group, server: Server) -> None:
        """Сервер — в закреплённые группы g; в исходной он остаётся."""
        self._win.ctrl.groups.add_pinned(g.id, server)

    def _on_copy_new(self, server: Server) -> None:
        self._win.ctrl.groups.new(server)

    def _on_slot_ping(self, group_id: str, server_id: str) -> None:
        if (found := self._ref(group_id, server_id)) and (srv := self._win.ctrl.store.catalog.find(found[1])):
            self._win.ctrl.probe.ping([srv])

    def _on_group_ping(self, group_id: str) -> None:
        if g := self._win.ctrl.store.groups.get(group_id):
            self._win.ctrl.probe.ping_group(g)

    def _on_lock(self, group_id: str, on: bool) -> None:
        self._win.ctrl.groups.set_locked(group_id, on)

    def _on_remove(self, group_id: str, server_id: str) -> None:
        self._win.ctrl.groups.remove_server(group_id, server_id)
