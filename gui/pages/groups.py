"""Колонка «Группы»: плашка «включить/выключить все», карточки групп: порт, рабочий
сервер или участники, трафик."""
from __future__ import annotations

import time
from datetime import timedelta
from typing import TYPE_CHECKING

import slint

from app.models import Group, Member
from common.parser.models import Server
from gui.kit.flags import flag
from gui.kit.texts import T
from gui.kit.theme import (ACCENT, GREEN, GREY, MUTED, RED, TEXT, YELLOW, fmt_clock, fmt_speed, ping_text, plain,
                           plural, split_flag)
from gui.kit.ui import Rows
from gui.present import group_status, source_title

if TYPE_CHECKING:
    from gui.window import MainWindow


class GroupsPanel:
    def __init__(self, win: "MainWindow") -> None:
        self._win = win
        self._cards = Rows()
        self._since: dict[str, float] = {}  # id группы → time.monotonic() перехода в «работает»
        self._port_edit: dict | None = None  # правка порта в карточке: id группы, черновик, ошибка
        g = win.ui.Groups
        g.cards = self._cards
        win.bind(g, power=self._on_power, add=self._on_add, select=self._on_select, menu=self._on_menu,
                 switch=self._on_switch, copy=self._on_copy, unbind=self._on_unbind,
                 member_pick=self._on_member_pick, member_menu=self._on_member_menu,
                 edit_port=self._on_edit_port, save_port=self._on_save_port, cancel_port=self._on_cancel_port,
                 port_typed=self._on_port_typed)
        self._timer = slint.Timer()
        self._timer.start(slint.TimerMode.Repeated, timedelta(seconds=1), self._on_tick)

    def rebuild(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        """Карточки по группам store: интерфейс получает только изменённые."""
        self._track()
        store = self._win.ctrl.store
        if self._port_edit and not store.group(self._port_edit["id"]):
            self._port_edit = None
        self._win.ui.Groups.empty = not store.groups
        self._win.ui.Groups.port_editing = self._port_edit is not None
        self._cards.show([self._card(g) for g in store.groups])
        self._show_power()

    def _card(self, g: Group) -> dict:
        ctrl, store = self._win.ctrl, self._win.ctrl.store
        status, tone = group_status(ctrl, g)
        srv = store.resolve(g)
        if srv:
            cc, name = split_flag(srv.name)
            server, server_tone = name or srv.name, TEXT
        elif g.server_name:
            cc, name = split_flag(g.server_name)
            server, server_tone = name + T.groups.missing, RED
        else:
            cc, server, server_tone = "", T.groups.no_servers, MUTED
        ping, ping_tone = ping_text(ctrl.pings.ms.get(srv.id, False) if srv else False)
        live = tone == GREEN
        stats = ctrl.ports.stats.get(g.port, {}) if live else {}
        working = store.member_of(g, srv) if srv else None
        many = len(g.members) > 1
        edit = self._port_edit if self._port_edit and self._port_edit["id"] == g.id else None
        return {
            "id": g.id, "name": g.name, "dim": not g.port, "selected": store.selected_group() is g, "live": live,
            "enabled": g.enabled, "power_tone": GREY if not g.enabled else tone if tone in (RED, YELLOW) else ACCENT,
            "status": status, "status_tone": tone,
            "timer": fmt_clock(time.monotonic() - self._since[g.id] if g.id in self._since else 0),
            "timer_tone": ACCENT if live else GREY,
            "listen": f"{store.settings.listen}:", "port": str(g.port) if g.port else "", "has_port": bool(g.port),
            "editing": bool(edit), "draft": edit["draft"] if edit else "", "port_error": edit["error"] if edit else "",
            "single": len(g.members) == 1, "server": server, "server_tone": server_tone, "flag": flag(cc),
            "source": source_title(ctrl, srv.source) if srv else "", "ping": ping, "ping_tone": ping_tone,
            "count": plural(len(g.members), T.groups.members_one, T.groups.members_few, T.groups.members_many),
            "members": [self._member(g, m, m is working) for m in g.members] if many else [],
            "up": T.groups.up.format(speed=fmt_speed(stats["up"]) if stats else "—"),
            "down": T.groups.down.format(speed=fmt_speed(stats["down"]) if stats else "—"),
        }

    def _member(self, g: Group, m: Member, working: bool) -> dict:
        ctrl = self._win.ctrl
        srv = ctrl.store.pick(g, m)
        source = source_title(ctrl, m.sub_id)
        cc, name = split_flag(srv.name if srv else m.server_name)
        if m.server_id:
            title, detail = name or m.server_name, source
        else:
            title, detail = name if srv else T.groups.no_servers, T.groups.member_sub.format(name=source)
        ping, ping_tone = ping_text(ctrl.pings.ms.get(srv.id, False) if srv else False)
        return {"title": title, "detail": detail, "flag": flag(cc), "ping": ping, "ping_tone": ping_tone,
                "working": working}

    def _track(self) -> None:
        ctrl, now = self._win.ctrl, time.monotonic()
        running = {g.id for g in ctrl.store.groups if group_status(ctrl, g)[1] == GREEN}
        self._since = {gid: self._since.get(gid, now) for gid in running}

    def _show_power(self) -> None:
        """Плашка: состояние, время работы, сколько включённых групп работает, их суммарный трафик."""
        ctrl, groups, ui = self._win.ctrl, self._win.ctrl.store.groups, self._win.ui.Groups
        enabled = [g for g in groups if g.enabled]
        ui.count = T.groups.count.format(n=len(groups), on=len(enabled))
        running = T.groups.running.format(n=len(self._since), total=len(enabled))
        if self._since:
            tone, caption = ACCENT, T.power.on
            clock = fmt_clock(time.monotonic() - min(self._since.values()))
        else:
            tones = {group_status(ctrl, g)[1] for g in enabled}
            tone, caption = (GREY, T.power.off) if not tones else (RED, T.power.error) if tones == {RED} \
                else (YELLOW, T.power.wait)
            clock = fmt_clock(0)
        ui.power_tone, ui.power_on, ui.state = tone, bool(self._since), caption
        ui.timer, ui.timer_tone = f"{clock} · {running}", tone if tone != GREY else MUTED
        stats = [s for g in groups if g.id in self._since and (s := ctrl.ports.stats.get(g.port))]
        up, down = sum(s["up"] for s in stats), sum(s["down"] for s in stats)
        ui.up = T.groups.up.format(speed=fmt_speed(up)) if stats else ""
        ui.down = T.groups.down.format(speed=fmt_speed(down)) if stats else ""

    def _group_menu(self, g: Group) -> None:
        """Меню группы: у карточки и в меню сервера."""
        socks, http = f"socks5://127.0.0.1:{g.port}", f"http://127.0.0.1:{g.port}"
        on = g.enabled
        self._win.menu([
            (T.groups.menu_edit, lambda: self._on_edit(g)),
            (T.groups.menu_disable if on else T.groups.menu_enable, lambda: self._on_set_enabled(g, not on)),
            (T.groups.menu_add_sub, self._sub_items(g)),
            (T.groups.menu_add_server, self._server_items(g)),
            (T.groups.ping_all, lambda: self._on_ping_all(g)),
            g.port and (T.groups.menu_copy.format(url=socks), lambda: self._win.on_copy(socks)),
            g.port and (T.groups.menu_copy.format(url=http), lambda: self._win.on_copy(http)),
            "-",
            (T.groups.menu_delete, lambda: self._on_delete(g)),
        ], g.name)

    def _sub_items(self, g: Group) -> list:
        """Подписки, ещё не входящие в группу целиком."""
        whole = {m.sub_id for m in g.members if not m.server_id}
        return [(source_title(self._win.ctrl, sid), lambda sid=sid: self._on_add_sub(g, sid))
                for sid in self._win.ctrl.store.sources() if sid not in whole]

    def _server_items(self, g: Group) -> list:
        """Серверы, которых нет в группе, по подпискам."""
        store = self._win.ctrl.store
        have = {s.id for s in store.servers_of(g)}
        return [(source_title(self._win.ctrl, sid), [(plain(s.name), lambda s=s: self._on_add_server(g, s))
                                                     for s in store.servers.get(sid, []) if s.id not in have])
                for sid in store.sources()]

    def _group(self, group_id: str) -> Group | None:
        return self._win.ctrl.store.group(group_id)

    # --- обработчики ---

    def _on_tick(self) -> None:
        """Таймеры плашки и карточек; состояния групп обновляют события контроллера."""
        self.refresh()

    def _on_power(self) -> None:
        ctrl = self._win.ctrl
        ctrl.set_all(not any(g.enabled for g in ctrl.store.groups))

    def _on_add(self) -> None:
        self._win.ctrl.add_group(T.groups.default_name, [])

    def _on_select(self, group_id: str) -> None:
        self._win.ctrl.select_group(group_id)
        self._win.servers.refresh_groups()
        self.refresh()

    def _on_menu(self, group_id: str) -> None:
        if g := self._group(group_id):
            self._group_menu(g)

    def _on_switch(self, group_id: str, on: bool) -> None:
        self._win.ctrl.set_group_enabled(group_id, on)
        self.refresh()  # группу без сервера не включить: кнопка остаётся выключенной

    def _on_copy(self, group_id: str) -> None:
        if g := self._group(group_id):
            self._win.on_copy(f"socks5://127.0.0.1:{g.port}")

    def _on_unbind(self, group_id: str) -> None:
        self._win.ctrl.release_port(group_id)

    def _on_edit_port(self, group_id: str) -> None:
        """Правка порта в карточке; у группы без порта черновик — свободный порт."""
        if g := self._group(group_id):
            self._port_edit = {"id": g.id, "draft": str(g.port or self._win.ctrl.free_port()), "error": ""}
            self.refresh()

    def _on_save_port(self, group_id: str, text: str) -> None:
        text = text.strip()
        err = self._win.ctrl.set_port(group_id, int(text)) if text.isdigit() else T.groups.port_digits
        if err:
            self._port_edit = {"id": group_id, "draft": text, "error": err}
        else:
            self._port_edit = None
            self._win.toast(T.groups.port_saved, GREEN)
        self.refresh()

    def _on_cancel_port(self) -> None:
        self._port_edit = None
        self.refresh()

    def _on_port_typed(self, group_id: str) -> None:
        """Ввод после ошибки: рамка и текст ошибки снимаются."""
        if self._port_edit and self._port_edit["id"] == group_id:
            self._port_edit["error"] = ""
            self.refresh()

    def _sub_servers(self, g: Group, m: Member) -> list:
        """Серверы участника-подписки: выбор рабочего."""
        return [(plain(s.name), lambda s=s: self._on_choose(g, s))
                for s in self._win.ctrl.store.servers.get(m.sub_id, [])]

    def _on_choose(self, g: Group, server: Server) -> None:
        self._win.ctrl.choose(g.id, server)

    def _on_member_pick(self, group_id: str, index: int) -> None:
        g = self._group(group_id)
        if g and index < len(g.members) and (srv := self._win.ctrl.store.pick(g, g.members[index])):
            self._win.ctrl.choose(g.id, srv)

    def _on_member_menu(self, group_id: str, index: int) -> None:
        g = self._group(group_id)
        if not g or index >= len(g.members):
            return
        m = g.members[index]
        srv = self._win.ctrl.store.pick(g, m)
        self._win.menu([
            not m.server_id and (T.groups.menu_pick, self._sub_servers(g, m)),
            srv and (T.section.check_ping, lambda: self._on_ping(srv)),
            (T.groups.menu_remove, lambda: self._on_remove_member(g, m)),
        ])

    def _on_ping(self, server: Server) -> None:
        self._win.ctrl.ping([server])

    def _on_remove_member(self, g: Group, m: Member) -> None:
        self._win.ctrl.remove_member(g.id, m)

    def _on_ping_all(self, g: Group) -> None:
        self._win.ctrl.ping_group(g)

    def _on_add_sub(self, g: Group, sub_id: str) -> None:
        self._win.ctrl.add_sub_to_group(g.id, sub_id)

    def _on_add_server(self, g: Group, server: Server) -> None:
        self._win.ctrl.add_to_group(g.id, server)

    def _on_edit(self, g: Group) -> None:
        self._win.dialogs.group(g, self._on_save_edited)

    def _on_save_edited(self, group_id: str, name: str, subs: list[str], port: int) -> str:
        return self._win.ctrl.update_group(group_id, name, subs, port)

    def _on_set_enabled(self, g: Group, on: bool) -> None:
        self._win.ctrl.set_group_enabled(g.id, on)

    def _on_delete(self, g: Group) -> None:
        self._win.confirm(T.groups.delete_title, T.groups.delete_ask.format(name=g.name),
                          lambda: self._on_delete_confirmed(g))

    def _on_delete_confirmed(self, g: Group) -> None:
        self._win.ctrl.remove_group(g.id)
