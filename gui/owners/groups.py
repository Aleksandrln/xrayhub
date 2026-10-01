"""Владелец панели «Группы» (макет gui/layout/groups.py) и подписчик событий группы: меню группы открывается
и с рамки, и с чипа в «Подписках»."""
from __future__ import annotations

import time
from tkinter import messagebox
from types import SimpleNamespace
from typing import TYPE_CHECKING

from app.models import Binding, Group, Member
from gui.kit.texts import T
from gui.kit.theme import GREEN, RED, fmt_clock, fmt_speed, split_flag
from gui.present import TONES, binding_status, group_status, source_title, tun_status

if TYPE_CHECKING:
    from .window import MainWindow


class GroupsPanel:
    def __init__(self, win: MainWindow) -> None:
        self._win = win
        self._ctrl = win.ctrl

    # --- данные ---

    def get_groups(self) -> SimpleNamespace:
        ctrl = self._ctrl
        core, core_tone = self._win.core_status()
        tun, tun_color = tun_status(ctrl)
        since = self._win.since
        return SimpleNamespace(
            power=self._power(), timer=fmt_clock(time.monotonic() - min(since.values()) if since else 0),
            groups=[self._group_item(g) for g in ctrl.store.groups],
            core=core.partition("\n")[0], core_detail=core.partition("\n")[2], core_tone=core_tone,
            routing=ctrl.store.settings.routing_enabled, tun=tun.splitlines()[0], tun_tone=TONES[tun_color])

    def _power(self) -> str:
        """Большая кнопка: "on" — работает хоть одна группа, иначе по включённым портам."""
        if self._win.since:
            return "on"
        colors = {binding_status(self._ctrl, b)[1] for b in self._ctrl.store.bindings if b.enabled}
        return "off" if not colors else "error" if colors == {RED} else "wait"

    def _group_item(self, g: Group) -> SimpleNamespace:
        store = self._ctrl.store
        chosen = store.resolve(g)
        working = store.member_of(g, chosen) if chosen else None
        status, color = group_status(self._ctrl, g)
        bindings = store.bindings_of(g.id)
        others = [SimpleNamespace(id=o.id, name=o.name) for o in store.groups if o is not g]
        return SimpleNamespace(
            id=g.id, name=g.name, selected=store.selected_group() is g, enabled=any(b.enabled for b in bindings),
            missing=split_flag(g.server_name)[1] if g.server_name and not chosen else "",
            ports=[self._port_item(b, others) for b in bindings],
            members=[self._member_item(g, m, m is working, status, color) for m in g.members])

    def _port_item(self, b: Binding, others: list[SimpleNamespace]) -> SimpleNamespace:
        return SimpleNamespace(id=b.id, port=b.port, enabled=b.enabled, tone=TONES[binding_status(self._ctrl, b)[1]],
                               listen=self._ctrl.store.settings.listen, others=others,
                               socks=f"socks5://127.0.0.1:{b.port}", http=f"http://127.0.0.1:{b.port}")

    def _member_item(self, g: Group, m: Member, working: bool, status: str, color: str) -> SimpleNamespace:
        """Подписка целиком: имя подписки, ниже её сервер. Один сервер: имя сервера, ниже подписка."""
        ctrl = self._ctrl
        srv = ctrl.store.pick(g, m)
        cc, name = split_flag(srv.name if srv else m.server_name)
        source = source_title(ctrl, m.sub_id)
        stats = [ctrl.ports.stats[b.port] for b in ctrl.store.bindings_of(g.id) if b.port in ctrl.ports.stats]
        running = working and color == GREEN and stats
        return SimpleNamespace(
            key=f"{m.sub_id}/{m.server_id}", group_id=g.id, sub_id=m.sub_id, server_id=srv.id if srv else "",
            single=bool(m.server_id), cc=cc, title=name if m.server_id else source,
            detail=source if m.server_id else name, found=srv is not None, working=working,
            status=status, tone=TONES[color] if working else "off", active=working and g.id in self._win.since,
            up=fmt_speed(sum(s["up"] for s in stats)) if running else "",
            down=fmt_speed(sum(s["down"] for s in stats)) if running else "",
            ping=ctrl.pings.ms.get(srv.id, False) if srv else False)

    # --- колбэки ---

    def on_power_all(self) -> None:
        self._ctrl.set_all(not any(b.enabled for b in self._ctrl.store.bindings))

    def on_add(self) -> None:
        self._ctrl.add_group(T.groups.default_name, [])

    def on_routing(self, on: bool) -> None:
        """Без прав администратора sing-box запросит их через UAC."""
        self._ctrl.set_routing(on)

    def on_restart_core(self) -> None:
        self._ctrl.restart_core()

    def on_member_power(self, m: SimpleNamespace) -> None:
        """Рабочий участник с включёнными портами — выключить порты, иначе сделать рабочим и включить."""
        store = self._ctrl.store
        if m.working and any(b.enabled for b in store.bindings_of(m.group_id)):
            self._ctrl.set_group_enabled(m.group_id, False)
        elif srv := self._member_server(m):
            self._ctrl.choose(m.group_id, srv)

    def on_member_ping(self, m: SimpleNamespace) -> None:
        """Рабочий — через поднятый порт группы, иначе временным xray."""
        up = next((b for b in self._ctrl.store.bindings_of(m.group_id) if self._ctrl.port_up(b.id)), None)
        if up and m.working:
            self._ctrl.ping_binding(up.id)
        elif srv := self._member_server(m):
            self._ctrl.ping([srv])

    def _member_server(self, m: SimpleNamespace):
        return next((s for s in self._ctrl.store.servers.get(m.sub_id, []) if s.id == m.server_id), None)

    def on_unbind(self, b: SimpleNamespace) -> None:
        self._ctrl.remove_binding(b.id)

    def on_port_toggle(self, b: SimpleNamespace) -> None:
        self._ctrl.set_enabled(b.id, not b.enabled)

    def on_move(self, b: SimpleNamespace, group_id: str) -> None:
        self._ctrl.move_binding(b.id, group_id)

    # --- подписки: events.Group, states.GroupForm, states.PortForm ---

    def on_group_select(self, g: SimpleNamespace) -> None:
        self._ctrl.select_group(g.id)

    def on_group_toggle(self, g: SimpleNamespace) -> None:
        self._ctrl.set_group_enabled(g.id, not g.enabled)

    def on_group_add_port(self, g: SimpleNamespace) -> None:
        self._ctrl.add_binding(g.id)

    def on_group_remove(self, g: SimpleNamespace) -> None:
        if messagebox.askyesno(T.groups.delete_title, T.groups.delete_ask.format(name=g.name),
                               parent=self.manager.root):
            self._ctrl.remove_group(g.id)

    def on_group_form_edit(self, result: tuple[str, list[str]], g: SimpleNamespace) -> None:
        name, subs = result
        self._ctrl.update_group(g.id, name, subs)

    def on_port_form_change(self, port: int, b: SimpleNamespace) -> str:
        """Текст ошибки (порт занят) показывается в диалоге."""
        return self._ctrl.set_port(b.id, port)
