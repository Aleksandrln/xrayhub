"""Панель «Группы»: рамка на каждую группу (порты, карточки участников) и строки состояния ядра."""
from __future__ import annotations

import time
import tkinter as tk
from tkinter import messagebox
from typing import TYPE_CHECKING

from app.models import Binding, Group, Member
from app.store import Store
from gui.dialogs import GroupDialog, PortDialog
from gui.kit.cache import Cache, KeyedPack
from gui.kit.flags import flag
from gui.kit.power import PowerButton
from gui.kit.texts import T
from gui.kit.theme import (ACCENT, BORDER, CARD, GREEN, GREY, MUTED, PANEL, RED, TEXT, YELLOW, fmt_clock,
                           fmt_speed, ping_text, px, split_flag)
from gui.kit.widgets import Box, Line, ScrollFrame, bind_tree, button, frame, header, label, popup, switch
from gui.present import binding_status, group_status, source_title

if TYPE_CHECKING:
    from gui.window import MainWindow


class _MemberCard(tk.Frame):
    """Участник группы: подписка целиком или один сервер. Рабочий — тот, чей сервер выбран в группе.
    Раскладка зависит только от вида участника, тексты и флаг — в refresh."""

    def __init__(self, master, box: "_GroupBox", m: Member) -> None:
        super().__init__(master, bg=CARD)
        self.box, self.member = box, m
        self.server_id = ""
        self.cache = Cache()
        self.build()

    def build(self) -> None:
        single = bool(self.member.server_id)
        self.columnconfigure(1, weight=1)
        self.power = PowerButton(self, 38, self.on_power, hint=T.hint.member_power)
        self.power.grid(row=0, column=0, rowspan=2, padx=px(12, 10), pady=px(12, 0))

        # Подписка целиком: имя подписки, ниже её сервер. Один сервер: имя сервера, ниже подписка.
        top = frame(self)
        top.grid(row=0, column=1, sticky="ew", padx=px(0, 12), pady=px(12, 0))
        line = frame(self)
        line.grid(row=1, column=1, sticky="ew", padx=px(0, 12), pady=px(4, 0))
        line.columnconfigure(0, weight=2)
        line.columnconfigure(1, weight=1)
        what = frame(line)
        what.grid(row=0, column=0, sticky="ew")
        self.flag = label(top if single else what)  # без флага — заглушка: высота та же
        self.flag.pack(side="left", padx=px(0, 6))
        self.ping = label(top, "", 10, MUTED)
        self.ping.pack(side="right")
        self.traffic = label(top, "", 9, MUTED)
        self.traffic.pack(side="right", padx=px(0, 8))
        self.title_line = Line(top, "", 11, bold=True)
        self.title_line.pack(side="left", fill="x", expand=True)
        self.sub_line = Line(what, "", 9, MUTED)
        self.sub_line.pack(side="left", fill="x", expand=True)
        self.status = Line(line, "", 9)
        self.status.configure(anchor="e")
        self.status.grid(row=0, column=1, sticky="ew", padx=px(6, 0))

        button(self, T.groups.ping, self.on_ping, "", "ping").grid(
            row=2, column=0, columnspan=2, sticky="ew", padx=px(12), pady=px(12))

    def show_member(self) -> None:
        ctrl, m = self.box.ctrl, self.member
        srv = ctrl.store.pick(self.box.group, m)
        self.server_id = srv.id if srv else ""
        source = source_title(ctrl, m.sub_id)
        cc, name = split_flag(srv.name if srv else m.server_name)
        self.cache.set(self.flag, image=flag(cc))
        if m.server_id:
            self.title_line.show(name)
            self.sub_line.show(source, MUTED)
        else:
            self.title_line.show(source)
            self.sub_line.show(name if srv else T.groups.no_servers, TEXT if srv else MUTED)

    def refresh(self, working: bool) -> None:
        ctrl, g = self.box.ctrl, self.box.group
        self.show_member()
        speed = ""
        if working:
            text, color = group_status(ctrl, g)
            since = self.box.panel._since.get(g.id)
            self.status.show(text, MUTED if color == GREY else color)
            self.power.show(ACCENT if since else color, bool(since))
            stats = [ctrl.ports.stats[b.port] for b in ctrl.store.bindings_of(g.id) if b.port in ctrl.ports.stats]
            if stats and color == GREEN:
                speed = T.groups.traffic.format(up=fmt_speed(sum(s["up"] for s in stats)),
                                                down=fmt_speed(sum(s["down"] for s in stats)))
        else:
            self.status.show(T.groups.reserve, MUTED)
            self.power.show(GREY, False)
        self.cache.set(self.traffic, text=speed)
        ptxt, pcolor = ping_text(ctrl.pings.ms.get(self.server_id, False))
        self.cache.set(self.ping, text=ptxt, fg=pcolor)

    # --- обработчики ---

    def on_power(self) -> None:
        """Рабочий участник с включёнными портами — выключить порты, иначе сделать рабочим и включить."""
        ctrl, g = self.box.ctrl, self.box.group
        if self.member is self.box.working() and any(b.enabled for b in ctrl.store.bindings_of(g.id)):
            ctrl.set_group_enabled(g.id, False)
        elif srv := ctrl.store.pick(g, self.member):
            ctrl.choose(g.id, srv)

    def on_ping(self) -> None:
        """Рабочий — через поднятый порт группы, иначе временным xray."""
        ctrl, g = self.box.ctrl, self.box.group
        up = next((b for b in ctrl.store.bindings_of(g.id) if ctrl.port_up(b.id)), None)
        if up and self.member is self.box.working():
            ctrl.ping_binding(up.id)
        elif srv := ctrl.store.pick(g, self.member):
            ctrl.ping([srv])


def _layout(store: Store, g: Group) -> tuple:
    """Всё, от чего зависит раскладка рамки группы: при изменении рамка строится заново."""
    return (g.id, store.settings.listen, tuple((b.id, b.port) for b in store.bindings_of(g.id)),
            tuple((m.sub_id, m.server_id) for m in g.members), bool(g.server_name and not store.resolve(g)))


class _GroupBox(Box):
    """Группа: порты сверху, ниже карточки участников."""

    def __init__(self, master, panel: "GroupsPanel", g: Group) -> None:
        super().__init__(master, g.name)
        self.panel, self.group = panel, g
        self.ctrl = panel._win.ctrl
        self.dots: dict[str, tk.Label] = {}  # id порта → точка состояния
        self.cards: list[_MemberCard] = []
        self.missing: Line | None = None
        self.cache = Cache()
        self.build()

    def build(self) -> None:
        g, store = self.group, self.ctrl.store
        listen = store.settings.listen
        bindings = store.bindings_of(g.id)
        for i, b in enumerate(bindings or [None]):
            row = frame(self.body)
            row.pack(fill="x", padx=px(8, 4), pady=px(0, 2))
            if b:
                button(row, "", lambda b=b: self.on_port_menu(b), "tool", "more", T.hint.port_menu).pack(side="right")
                button(row, T.groups.unbind, lambda b=b: self.on_unbind(b), "tool").pack(side="right")
                self.dots[b.id] = label(row, "●", 10)
                self.dots[b.id].pack(side="left", padx=px(4, 6))
                label(row, f"{listen}:{b.port}", 10, bold=True).pack(side="left")
                button(row, "", lambda b=b: self.on_copy(b), "tool", "copy", T.hint.copy).pack(side="left",
                                                                                           padx=px(4, 0))
            else:
                label(row, T.groups.no_ports, 9, MUTED).pack(side="left", padx=px(4, 0))
            if i == 0:
                button(row, T.groups.add_port, self.on_add_port).pack(side="right", padx=px(0, 4))

        if g.server_name and not store.resolve(g):
            self.missing = Line(self.body, "", 9, RED)
            self.missing.pack(fill="x", padx=px(12, 8))
        for m in g.members:
            card = _MemberCard(self.body, self, m)
            card.pack(fill="x", padx=px(8), pady=px(6, 0))
            self.cards.append(card)
        if not self.cards:
            label(self.body, T.groups.no_members, 9, MUTED, justify="left", wraplength=px(340)).pack(
                anchor="w", padx=px(12, 8), pady=px(6, 0))
        frame(self.body, height=px(8)).pack(fill="x")
        bind_tree(self, "<Button-1>", self.on_click)
        bind_tree(self, "<Button-3>", self.on_menu)

    def working(self) -> Member | None:
        store = self.ctrl.store
        srv = store.resolve(self.group)
        return store.member_of(self.group, srv) if srv else None

    def set_group(self, g: Group) -> None:
        """Группа из store: раскладка та же (_layout), объекты могли смениться."""
        self.group = g
        for card, m in zip(self.cards, g.members):
            card.member = m
        self.refresh()

    def refresh(self) -> None:
        ctrl, g = self.ctrl, self.group
        for b in ctrl.store.bindings_of(g.id):
            if dot := self.dots.get(b.id):
                self.cache.set(dot, fg=binding_status(ctrl, b)[1])
        if self.missing:
            self.missing.show(split_flag(g.server_name)[1] + T.groups.missing)
        working = self.working()
        for card in self.cards:
            card.refresh(card.member is working)
        selected = ctrl.store.selected_group() is g
        self.show(ACCENT if selected else MUTED, ACCENT if selected else BORDER, g.name)

    # --- обработчики ---

    def on_click(self, _e=None) -> None:
        self.panel._win.subs.select(self.group.id)

    def on_copy(self, b: Binding) -> None:
        self.panel._win.on_copy(f"socks5://127.0.0.1:{b.port}")

    def on_unbind(self, b: Binding) -> None:
        self.ctrl.remove_binding(b.id)

    def on_add_port(self) -> None:
        self.ctrl.add_binding(self.group.id)

    def on_port_menu(self, b: Binding) -> None:
        self.panel._on_binding_menu(b)

    def on_menu(self, _e=None) -> None:
        self.panel.on_group_menu(self.group)


class GroupsPanel(tk.Frame):
    def __init__(self, master, win: "MainWindow") -> None:
        super().__init__(master, bg=PANEL, width=px(420))
        self._win = win
        self._props = Cache()
        self._since: dict[str, float] = {}  # id группы → time.monotonic() перехода в «работает»
        self._build()
        self.after(1000, self._on_tick)

    # --- построение ---

    def _build(self) -> None:
        self.pack_propagate(False)
        header(self, T.groups.title).pack(fill="x", padx=px(18), pady=px(16, 4))
        self._power = PowerButton(self, 140, self._on_power, big=True, hint=T.hint.power_all)
        self._power.pack(pady=px(0, 8))
        button(self, T.groups.add, self._on_add, "accent").pack(anchor="w", padx=px(18), pady=px(0, 12))
        core_bar = frame(self, CARD)
        core_bar.pack(fill="x", side="bottom")
        tun_bar = frame(self, CARD)
        tun_bar.pack(fill="x", side="bottom", pady=px(0, 1))
        self._tun_dot = label(tun_bar, "●", color=GREY)
        self._tun_dot.pack(side="left", padx=px(12, 6), pady=px(8))
        self._routing = tk.BooleanVar()
        switch(tun_bar, self._routing, self._on_routing).pack(side="right", padx=px(8))
        self._tun_line = Line(tun_bar, "", 9, MUTED)
        self._tun_line.pack(side="left", fill="x", expand=True)
        self._core_dot = label(core_bar, "●", color=GREY)
        self._core_dot.pack(side="left", padx=px(12, 6), pady=px(8))
        button(core_bar, "", self._on_restart_core, "tool", "refresh", T.hint.restart_core).pack(side="right", padx=px(6))
        lines = frame(core_bar)
        lines.pack(side="left", fill="x", expand=True)
        self._core_lines = [Line(lines, "", 9), Line(lines, "", 9, MUTED)]
        for w in self._core_lines:
            w.pack(fill="x")
        self._scroll = ScrollFrame(self)
        self._scroll.pack(fill="both", expand=True, padx=px(8, 0))
        self._empty = label(self._scroll.body, T.groups.empty, 10, MUTED, justify="left", wraplength=px(360))
        self._boxes = KeyedPack(self._scroll.body, self._box_key, self._new_box, _GroupBox.set_group,
                            fill="x", pady=px(0, 12), padx=px(0, 8))

    def _box_key(self, g: Group) -> tuple:
        return _layout(self._win.ctrl.store, g)

    def _new_box(self, g: Group) -> _GroupBox:
        return _GroupBox(self._scroll.body, self, g)

    def rebuild(self) -> None:
        """Рамки по группам store: новая строится только у группы, у которой сменилась раскладка."""
        self._track()
        groups = self._win.ctrl.store.groups
        self._boxes.sync(groups)
        if groups:
            self._empty.pack_forget()
        else:
            self._empty.pack(anchor="w", pady=px(10), padx=px(6))
        self._show_power()

    def refresh(self) -> None:
        self._track()
        for box in self._boxes.widgets.values():
            box.refresh()
        self._show_power()

    def _track(self) -> None:
        ctrl, now = self._win.ctrl, time.monotonic()
        running = {g.id for g in ctrl.store.groups if group_status(ctrl, g)[1] == GREEN}
        self._since = {gid: self._since.get(gid, now) for gid in running}

    def _show_power(self) -> None:
        ctrl = self._win.ctrl
        if self._since:
            timer = fmt_clock(time.monotonic() - min(self._since.values()))
            self._power.show(ACCENT, True, T.power.on, timer)
            return
        colors = {binding_status(ctrl, b)[1] for b in ctrl.store.bindings if b.enabled}
        if not colors:
            self._power.show(GREY, False, T.power.off, fmt_clock(0))
        elif colors == {RED}:
            self._power.show(RED, False, T.power.error, fmt_clock(0))
        else:
            self._power.show(YELLOW, False, T.power.wait, fmt_clock(0))

    def show_core(self, text: str, color: str) -> None:
        """Первая строка text — состояние, вторая — версия или причина сбоя."""
        self._props.set(self._core_dot, fg=color)
        first, _, second = text.partition("\n")
        self._core_lines[0].show(first)
        self._core_lines[1].show(second)

    def show_tun(self, text: str, color: str) -> None:
        """Строка маршрутизации (sing-box) рядом со статусом ядра."""
        if self._routing.get() != (on := self._win.ctrl.store.settings.routing_enabled):
            self._routing.set(on)
        self._props.set(self._tun_dot, fg=color)
        self._tun_line.show(f"{T.tun.routing}: {text}")

    def on_group_menu(self, g: Group) -> None:
        """Меню группы: у карточки и у чипа группы на странице «Подписки»."""
        on = any(b.enabled for b in self._win.ctrl.store.bindings_of(g.id))
        popup(self, [
            (T.groups.menu_edit, lambda: self._on_edit(g)),
            (T.groups.menu_add_port, lambda: self._on_add_port(g)),
            (T.groups.menu_disable if on else T.groups.menu_enable, lambda: self._on_set_enabled(g, not on)),
            "-",
            (T.groups.menu_delete, lambda: self._on_delete(g)),
        ])

    def _on_binding_menu(self, b: Binding) -> None:
        """Меню порта в карточке группы."""
        socks, http = f"socks5://127.0.0.1:{b.port}", f"http://127.0.0.1:{b.port}"
        others = [g for g in self._win.ctrl.store.groups if g.id != b.group_id]
        popup(self, [
            (T.ports.menu_disable if b.enabled else T.ports.menu_enable, lambda: self._on_toggle(b)),
            (T.ports.menu_change, lambda: self._on_change_port(b)),
            others and (T.ports.menu_group, [(g.name, lambda g=g: self._on_move(b, g.id)) for g in others]),
            (T.ports.menu_copy.format(url=socks), lambda: self._win.on_copy(socks)),
            (T.ports.menu_copy.format(url=http), lambda: self._win.on_copy(http)),
            "-",
            (T.ports.menu_remove, lambda: self._on_remove(b)),
        ])

    # --- обработчики ---

    def _on_tick(self) -> None:
        """Таймер большой кнопки; состояния групп обновляют события контроллера."""
        self._track()
        self._show_power()
        self.after(1000, self._on_tick)

    def _on_power(self) -> None:
        ctrl = self._win.ctrl
        ctrl.set_all(not any(b.enabled for b in ctrl.store.bindings))

    def _on_routing(self) -> None:
        self._win.on_set_routing(self._routing.get())

    def _on_restart_core(self) -> None:
        self._win.ctrl.restart_core()

    def _on_add(self) -> None:
        self._win.ctrl.add_group(T.groups.default_name, [])

    def _on_edit(self, g: Group) -> None:
        GroupDialog(self._win, self._win.ctrl, g, self._on_save_edited)

    def _on_save_edited(self, group_id: str, name: str, subs: list[str]) -> None:
        self._win.ctrl.update_group(group_id, name, subs)

    def _on_add_port(self, g: Group) -> None:
        self._win.ctrl.add_binding(g.id)

    def _on_set_enabled(self, g: Group, on: bool) -> None:
        self._win.ctrl.set_group_enabled(g.id, on)

    def _on_delete(self, g: Group) -> None:
        if messagebox.askyesno(T.groups.delete_title, T.groups.delete_ask.format(name=g.name), parent=self._win):
            self._win.ctrl.remove_group(g.id)

    def _on_toggle(self, b: Binding) -> None:
        self._win.ctrl.set_enabled(b.id, not b.enabled)

    def _on_move(self, b: Binding, group_id: str) -> None:
        self._win.ctrl.move_binding(b.id, group_id)

    def _on_remove(self, b: Binding) -> None:
        self._win.ctrl.remove_binding(b.id)

    def _on_change_port(self, b: Binding) -> None:
        PortDialog(self._win, b.port, lambda port: self._on_set_port(b, port))

    def _on_set_port(self, b: Binding, port: int) -> str:
        return self._win.ctrl.set_port(b.id, port)
