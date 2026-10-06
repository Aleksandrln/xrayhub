"""Карточки обычных групп: порт, закреплённые серверы и свободный, трафик, время работы, приложения; меню сервера
карточки."""
from __future__ import annotations

import time
from typing import TYPE_CHECKING

from app.state.models import Group, Ref
from common.parser.models import Server
from gui.kit.flags import flag
from gui.kit.texts import T
from gui.kit.theme import ACCENT, GREY, fmt_clock, fmt_traffic, ping_text, plain, split_flag
from gui.kit.ui import Rows
from gui.present import group_status, group_title, source_title
from .port import PortEdit
from .shared import apps_row, base_row

if TYPE_CHECKING:
    from gui.window import MainWindow


class Cards:
    def __init__(self, win: MainWindow, port: PortEdit) -> None:
        self._win = win
        self._port = port
        self._rows = Rows()
        g = win.ui.Groups
        g.cards = self._rows
        win.bind(g, add=self._on_add, select=self._on_select, slot_pick=self._on_slot_pick, slot_pin=self._on_slot_pin,
                 slot_menu=self._on_slot_menu)

    def show(self, groups: list[Group], since: dict[str, float], picked: set[str] | None, open_id: str) -> None:
        """since — id группы → time.monotonic() перехода в «работает»; picked — режим выбора; open_id — раскрытая
        группа: серверы списком (не в режиме выбора), приложения сеткой."""
        rules = self._win.ctrl.store.rules
        self._rows.show([self._card(g, since) | apps_row(g, rules.of(g), picked, g.id == open_id, group_title(g))
                         | {"open": g.id == open_id and picked is None} for g in groups])

    def _card(self, g: Group, since: dict[str, float]) -> dict:
        ctrl, store = self._win.ctrl, self._win.ctrl.store
        status, tone = group_status(ctrl, g)
        row = base_row(g, tone)
        found = store.catalog.locate(g)
        refs = g.refs
        current = next((r for r in refs if g.working and r.server_id == g.working), refs[0] if refs else None)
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
            "current": self._slot(g, current or Ref("", ""), found), "has_current": current is not None,
            "pins": str(len(g.pinned)) if g.pinned else "",
        }

    def _slot(self, g: Group, ref: Ref, found: dict[str, Server]) -> dict:
        ctrl = self._win.ctrl
        srv = found.get(ref.server_id)
        cc, name = split_flag(srv.name if srv else ref.name)
        ping, ping_tone = ping_text(ctrl.pings.ms.get(srv.id, False) if srv else False)
        return {"key": ref.server_id, "name": name or ref.name, "missing": srv is None and bool(ref.server_id),
                "detail": source_title(ctrl, ref.sub_id) if srv else T.groups.missing, "flag": flag(cc),
                "ping": ping, "ping_tone": ping_tone, "working": bool(g.working) and g.working == ref.server_id}

    def _ref(self, group_id: str, server_id: str) -> tuple[Group, Ref] | None:
        g = self._win.ctrl.store.groups.get(group_id)
        ref = next((r for r in g.refs if r.server_id == server_id), None) if g else None
        return (g, ref) if ref else None

    # --- обработчики ---

    def _on_add(self) -> None:
        self._win.ctrl.groups.add(T.groups.default_name)

    def _on_select(self, group_id: str) -> None:
        """Выбранная группа одна: выбор автогруппы снимается."""
        self._win.groups.autos.deselect()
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
