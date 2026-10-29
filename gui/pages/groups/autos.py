"""Строки автогрупп (временных групп; сервер, состояние и адрес, приложения), выбранная автогруппа — цель клика
по списку серверов, смена сервера."""
from __future__ import annotations

import time
from typing import TYPE_CHECKING

from app.state.models import Group, Ref
from common.parser.models import Server
from gui.kit.flags import flag
from gui.kit.texts import T
from gui.kit.theme import ACCENT, GREY, RED, fmt_clock, fmt_speed, ping_text, split_flag
from gui.kit.ui import Rows
from gui.present import ago, group_title, source_title
from .edit import FieldEdit
from .shared import LOOPBACK, address, apps_row, base_row, row_status, undo_auto

if TYPE_CHECKING:
    from gui.window import MainWindow


class Autos:
    def __init__(self, win: MainWindow, edit: FieldEdit) -> None:
        self._win = win
        self._edit = edit
        self._rows = Rows()
        self._selected = ""  # id выбранной автогруппы
        g = win.ui.Groups
        g.autos = self._rows
        win.bind(g, change_server=self._on_change_server)

    def show(self, groups: list[Group], since: dict[str, float], picked: set[str] | None, open_id: str) -> None:
        """since — id группы → time.monotonic() перехода в «работает»; picked — режим выбора: все строки раскрыты,
        у приложений флажки; open_id — раскрытая группа."""
        self._rows.show([self._auto_row(g, since, picked, open_id) for g in groups])

    def _auto_row(self, g: Group, since: dict[str, float], picked: set[str] | None, open_id: str) -> dict:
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
        stats = ctrl.ports.stats.get(g.port) if row["live"] else None
        return row | self._edit.fields(g) | apps_row(g, store.rules.of(g), picked, g.id == open_id, name or ref.name) | {
            "name": name or ref.name, "flag": flag(cc), "has_flag": bool(cc), "missing": missing,
            "power_tone": RED if missing else row["power_tone"], "selected": g.id == self._selected,
            "status": status, "status_tone": tone, "source": source,
            "timer": fmt_clock(time.monotonic() - since[g.id] if g.id in since else 0),
            "timer_tone": ACCENT if row["live"] else GREY, "listen": f"{LOOPBACK}:",
            "address": address(g), "ping": ping, "ping_tone": ping_tone,
            "traffic": T.groups.down.format(speed=fmt_speed(stats["down"])) if stats else "",
        }

    def target(self) -> Group | None:
        """Выбранная автогруппа: клик по списку серверов меняет её сервер."""
        g = self._win.ctrl.store.groups.get(self._selected)
        return g if g and g.auto else None

    def select(self, group_id: str) -> None:
        """Выбранная группа одна: выбор обычной снимается."""
        self._selected = group_id
        self._win.ctrl.groups.select("")

    def deselect(self) -> None:
        self._selected = ""

    def connect(self, server: Server) -> None:
        if g := self.target():
            self._on_server(g.id, server)

    def server_panel(self, g: Group) -> None:
        self._win.dialogs.auto_server(g, lambda s: self._on_server(g.id, s), True)

    # --- обработчики ---

    def _on_change_server(self, group_id: str) -> None:
        """Выбор сервера под кнопкой строки: место панели задала разметка (Dialogs.server-*)."""
        if g := self._win.ctrl.store.groups.get(group_id):
            self.server_panel(g)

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
            self._win.groups.replaced(group_id, twin.id)
        undo_auto(self._win, text, change)
