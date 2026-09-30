"""Панель «Группы»: карточка на каждую группу (рабочий сервер, порты группы) и строки состояния ядра."""
from __future__ import annotations

import time
import tkinter as tk
from tkinter import messagebox
from typing import TYPE_CHECKING

from app.models import Binding, Group, Member
from gui.dialogs import GroupDialog, PortDialog
from gui.kit.flags import flag
from gui.kit.power import PowerButton
from gui.kit.texts import T
from gui.kit.theme import (ACCENT, CARD, GREEN, GREY, MUTED, PANEL, RED, TEXT, YELLOW, fmt_clock, fmt_speed,
                           ping_text, px, split_flag)
from gui.kit.widgets import Line, ScrollFrame, bind_tree, button, frame, header, label, popup, switch
from gui.present import binding_status, group_sources, group_status

if TYPE_CHECKING:
    from gui.window import MainWindow


class _GroupCard(tk.Frame):
    def __init__(self, master, panel: "GroupsPanel", g: Group) -> None:
        super().__init__(master, bg=CARD, highlightthickness=px(2), cursor="hand2")
        self.panel, self.group = panel, g
        self.ctrl = panel._win.ctrl
        srv = self.ctrl.store.resolve(g)
        self.server_id = srv.id if srv else ""
        self.dots: dict[str, tk.Label] = {}  # id порта → точка состояния
        self.build(srv)
        self.refresh()

    def build(self, srv) -> None:
        g = self.group
        self.columnconfigure(1, weight=1)
        self.power = PowerButton(self, 40, self.on_toggle, hint=T.hint.group_power)
        self.power.grid(row=0, column=0, padx=px(12, 10), pady=px(10, 0))

        # Имя по центру кнопки питания; строка таймера появляется, когда в ней есть что показать.
        head = frame(self)
        head.grid(row=0, column=1, sticky="ew", padx=px(0, 6), pady=px(10, 0))
        top = frame(head)
        top.pack(fill="x")
        button(top, "", self.on_menu, "tool", "more", T.hint.group_menu).pack(side="right")
        Line(top, g.name, 11, bold=True).pack(side="left", fill="x", expand=True)

        self.info = frame(head)
        self.timer = label(self.info, "", 10, ACCENT)
        self.timer.pack(side="left")
        self.traffic = label(self.info, "", 9, MUTED)
        self.traffic.pack(side="left", padx=px(10, 0))
        self.ping = label(self.info, "", 10, MUTED)
        self.ping.pack(side="right", padx=px(0, 6))

        # Сервер слева, подписки группы по центру, статус справа.
        missing = g.server_name if not srv else ""
        cc, name = split_flag(srv.name) if srv else ("", missing or T.groups.no_server)
        line = frame(self)
        line.grid(row=1, column=0, columnspan=2, sticky="ew", padx=px(12), pady=px(8, 0))
        for i, weight in enumerate((2, 1, 1)):
            line.columnconfigure(i, weight=weight)
        server = frame(line)
        server.grid(row=0, column=0, sticky="ew")
        label(server, image=flag(cc)).pack(side="left", padx=px(0, 6))  # без флага — заглушка: высота та же
        Line(server, name + (T.groups.missing if missing else ""),
             color=TEXT if srv else RED).pack(side="left", fill="x", expand=True)
        sources = Line(line, group_sources(self.ctrl, g), 9, MUTED)
        sources.configure(anchor="center")
        sources.grid(row=0, column=1, sticky="ew", padx=px(6))
        self.status = Line(line, "", 9)
        self.status.configure(anchor="e")
        self.status.grid(row=0, column=2, sticky="ew")

        ports = frame(self)
        ports.grid(row=2, column=0, columnspan=2, sticky="ew", padx=px(12, 6), pady=px(6, 0))
        listen = self.ctrl.store.settings.listen
        for b in self.ctrl.store.bindings_of(g.id):
            row = frame(ports)
            row.pack(fill="x", pady=px(1, 0))
            self.dots[b.id] = label(row, "●", 10)
            self.dots[b.id].pack(side="left", padx=px(0, 6))
            label(row, f"{listen}:{b.port}", 10, bold=True).pack(side="left")
            button(row, "", lambda b=b: self.on_port_menu(b), "tool", "more", T.hint.port_menu).pack(side="right")
            copy = button(row, T.groups.copy, lambda b=b: self.on_copy(b), hint=T.hint.copy)
            copy.configure(padding=px(10, 3, 10, 4))
            copy.pack(side="right", padx=px(0, 4))
        if not self.dots:
            label(ports, T.groups.no_ports, 9, MUTED).pack(anchor="w")

        bar = frame(self)
        bar.grid(row=3, column=0, columnspan=2, sticky="ew", padx=px(10), pady=px(8, 10))
        actions = ((T.groups.ping, self.on_ping, "ping"), (T.groups.add_port, self.on_add_port, ""))
        for i, (text, on_action, icon) in enumerate(actions):
            bar.columnconfigure(i, weight=1, uniform="actions")
            button(bar, text, on_action, "", icon).grid(row=0, column=i, sticky="ew", padx=px(3 if i else 0, 0))
        bind_tree(self, "<Button-1>", self.on_click)
        bind_tree(self, "<Button-3>", self.on_menu)

    def refresh(self) -> None:
        ctrl, bindings = self.ctrl, self.ctrl.store.bindings_of(self.group.id)
        text, color = group_status(ctrl, self.group)
        self.status.show(text, MUTED if color == GREY else color)
        for b in bindings:
            if dot := self.dots.get(b.id):
                dot.configure(fg=binding_status(ctrl, b)[1])
        stats = [ctrl.ports.stats[b.port] for b in bindings if b.port in ctrl.ports.stats]
        speed = T.groups.traffic.format(up=fmt_speed(sum(s["up"] for s in stats)),
                                        down=fmt_speed(sum(s["down"] for s in stats))) if stats else ""
        self.traffic.configure(text=speed if color == GREEN else "")
        since = self.panel._since.get(self.group.id)
        self.timer.configure(text=fmt_clock(time.monotonic() - since) if since else "")
        self.power.show(ACCENT if since else color, bool(since))
        edge = ACCENT if self.group.id in self.panel._win.subs.targets() else PANEL
        self.configure(highlightbackground=edge, highlightcolor=edge)
        ptxt, pcolor = ping_text(ctrl.pings.ms.get(self.server_id, False))
        self.ping.configure(text=ptxt, fg=pcolor)
        if since or ptxt:
            self.info.pack(fill="x")
        else:
            self.info.pack_forget()

    # --- обработчики ---

    def on_toggle(self) -> None:
        on = not any(b.enabled for b in self.ctrl.store.bindings_of(self.group.id))
        self.ctrl.set_group_enabled(self.group.id, on)

    def on_click(self, _e=None) -> None:
        self.panel._win.subs.select_target(self.group.id)

    def on_copy(self, b: Binding) -> None:
        self.panel._win.on_copy(f"socks5://127.0.0.1:{b.port}")

    def on_ping(self) -> None:
        """Через порт группы, если он поднят, иначе — временным xray."""
        ctrl = self.ctrl
        if up := next((b for b in ctrl.store.bindings_of(self.group.id) if ctrl.port_up(b.id)), None):
            ctrl.ping_binding(up.id)
        elif srv := ctrl.store.resolve(self.group):
            ctrl.ping([srv])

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
        self._cards: dict[str, _GroupCard] = {}
        self._since: dict[str, float] = {}  # id группы → time.monotonic() перехода в «работает»
        self._build()
        self.after(1000, self._on_tick)

    # --- построение ---

    def _build(self) -> None:
        self.pack_propagate(False)
        header(self, T.groups.title, (T.groups.add, self._on_add, "accent")).pack(fill="x", padx=px(18),
                                                                                 pady=px(16, 4))
        self._power = PowerButton(self, 140, self._on_power, big=True, hint=T.hint.power_all)
        self._power.pack(pady=px(0, 10))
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
        self._box = ScrollFrame(self)
        self._box.pack(fill="both", expand=True, padx=px(8, 0))
        self._empty = label(self._box.body, T.groups.empty, 10, MUTED, justify="left", wraplength=px(360))

    def rebuild(self) -> None:
        for c in self._cards.values():
            c.destroy()
        self._cards.clear()
        self._empty.pack_forget()
        self._track()
        for g in self._win.ctrl.store.groups:
            card = _GroupCard(self._box.body, self, g)
            card.pack(fill="x", pady=px(0, 8), padx=px(0, 8))
            self._cards[g.id] = card
        if not self._cards:
            self._empty.pack(anchor="w", pady=px(10), padx=px(6))
        self._show_power()

    def refresh(self) -> None:
        self._track()
        for c in self._cards.values():
            c.refresh()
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
        self._core_dot.configure(fg=color)
        first, _, second = text.partition("\n")
        self._core_lines[0].show(first)
        self._core_lines[1].show(second)

    def show_tun(self, text: str, color: str) -> None:
        """Строка маршрутизации (sing-box) рядом со статусом ядра."""
        self._routing.set(self._win.ctrl.store.settings.routing_enabled)
        self._tun_dot.configure(fg=color)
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
        self.refresh()
        self.after(1000, self._on_tick)

    def _on_power(self) -> None:
        ctrl = self._win.ctrl
        ctrl.set_all(not any(b.enabled for b in ctrl.store.bindings))

    def _on_routing(self) -> None:
        self._win.on_set_routing(self._routing.get())

    def _on_restart_core(self) -> None:
        self._win.ctrl.restart_core()

    def _on_add(self) -> None:
        GroupDialog(self._win, self._win.ctrl, self._on_save_new)

    def _on_save_new(self, _group_id: str, name: str, subs: list[str]) -> None:
        self._win.ctrl.add_group(name, [Member(s) for s in subs])

    def _on_edit(self, g: Group) -> None:
        GroupDialog(self._win, self._win.ctrl, self._on_save_edited, g)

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
