"""Карточки групп: порт, закреплённые серверы и свободный, трафик, время работы, приложения; меню сервера
карточки."""
from __future__ import annotations

import time
from typing import TYPE_CHECKING

from app.state.models import Group, Ref
from common.parser.models import Server
from gui.kit.flags import flag
from common.texts import T
from gui.kit.theme import ACCENT, GREEN, GREY, RED, YELLOW, fmt_clock, ping_text, plain_name, split_flag
from gui.kit.ui import Rows
from gui.present import group_status, group_title, off_fate, source_title, switch_status
from .counters import Counters, traffic_cells
from .edit import FieldEdit
from .shared import apps_row, pin_items, undo_free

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

    def show(self, groups: list[Group], counters: Counters, picked: set[tuple[str, str]] | None,
             open_id: str) -> None:
        """counters — время работы и объём трафика групп; picked — режим выбора; open_id — раскрытая группа."""
        ctrl = self._win.ctrl
        fate = off_fate(ctrl)
        self._rows.show([self._card(g, counters, fate)
                         | apps_row(g, ctrl.store.rules.apps_in(g), picked, g.id == open_id, fate) for g in groups])

    def _card(self, g: Group, counters: Counters, fate: str) -> dict:
        """Кнопка, время и скорость — по switch_status: смена сервера их не гасит; плашка и фон — по group_status.
        traffic — скорость, пока группа включена, и объём с запуска приложения или сброса; fate — у выключенной
        группы: куда идёт трафик её приложений (present.off_fate)."""
        ctrl, store = self._win.ctrl, self._win.ctrl.store
        status, tone = group_status(ctrl, g)
        switched = switch_status(ctrl, g)[1]
        on = switched == GREEN
        found = store.catalog.found(g)
        stats = ctrl.ports.stats.get(g.id) if on else None
        up, down = counters.volume.get(g.id, (0, 0))
        return self._edit.fields(g) | {
            "id": g.id, "name": group_title(g), "live": tone == GREEN, "enabled": g.enabled,
            "power_tone": GREY if not g.enabled else switched if switched in (RED, YELLOW) else ACCENT,
            "port": str(g.port) if g.port else "",
            "dim": not g.refs, "selected": store.selected_group() is g, "locked": g.locked,
            "status": status, "status_tone": tone, "fate": "" if g.enabled else fate,
            "timer": fmt_clock(time.monotonic() - counters.since[g.id] if g.id in counters.since else 0),
            "timer_tone": ACCENT if on else GREY,
            "listen": f"{store.settings.listen}:", "has_port": bool(g.port),
            "traffic": traffic_cells((stats.up, stats.down) if stats else None, (up, down))
            if stats or up or down else [],
            "pinned_title": T.groups.pinned.format(n=len(g.pinned)),
            "pinned": [self._slot(g, r, found) for r in g.pinned],
            "free": self._slot(g, g.free, found) if g.free else self._slot(g, Ref("", "", "", T.groups.free_empty), {}),
            "working": next((i for i, r in enumerate(g.pinned) if g.working and r.server_id == g.working), -1),
        }

    def _slot(self, g: Group, ref: Ref, found: dict[str, Server]) -> dict:
        ctrl = self._win.ctrl
        srv = found.get(ref.server_id)
        cc, name = split_flag(srv.name if srv else ref.name)
        ping, ping_tone = ping_text(ctrl.pings.ms.get(srv.id, False) if srv else False)
        return {"key": ref.server_id, "name": name or ref.name, "missing": srv is None and bool(ref.server_id),
                "gone": bool(srv and srv.gone),
                "detail": source_title(ctrl, ref.sub_id) if srv and not srv.gone
                else T.groups.missing if ref.server_id else "",
                "flag": flag(cc), "has_flag": bool(cc),
                "ping": ping, "ping_tone": ping_tone, "working": bool(g.working) and g.working == ref.server_id}

    def _ref(self, group_id: str, server_id: str) -> tuple[Group, Ref] | None:
        g = self._win.ctrl.store.groups.get(group_id)
        ref = g.ref(server_id) if g else None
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
            srv and (T.groups.menu_copy_to, pin_items(self._win.ctrl, srv, lambda x: self._on_copy_to(x, srv),
                                                      lambda: self._on_copy_new(srv), skip=g)),
            srv and (T.section.check_ping, lambda: self._on_slot_ping(group_id, server_id)),
            edit and "-",
            edit and (T.groups.menu_remove, lambda: self._on_remove(group_id, server_id)),
        ], plain_name(ref.name))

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
