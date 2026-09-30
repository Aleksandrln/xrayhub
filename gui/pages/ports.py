"""Панель «Порты»: карточка на каждую привязку и строка состояния ядра."""
from __future__ import annotations

import time
import tkinter as tk
from typing import TYPE_CHECKING

from app.models import Binding
from gui.dialogs import PortDialog
from gui.kit.flags import flag
from gui.kit.power import PowerButton
from gui.kit.texts import T
from gui.kit.theme import (ACCENT, CARD, GREEN, GREY, MUTED, PANEL, RED, TEXT, YELLOW, fmt_clock, fmt_speed,
                           ping_text, px, split_flag)
from gui.kit.widgets import Line, ScrollFrame, bind_tree, button, frame, header, label, popup, switch
from gui.present import binding_status, group_title

if TYPE_CHECKING:
    from gui.window import MainWindow


class _PortCard(tk.Frame):
    def __init__(self, master, panel: "PortsPanel", b: Binding) -> None:
        super().__init__(master, bg=CARD, highlightthickness=px(2), cursor="hand2")
        self.panel, self.binding = panel, b
        self.ctrl = panel._win.ctrl
        srv = self.ctrl.store.resolve(b)
        self.server_id = srv.id if srv else ""
        self.build(srv)
        self.refresh()

    def build(self, srv) -> None:
        b = self.binding
        self.columnconfigure(1, weight=1)
        self.power = PowerButton(self, 40, self.on_toggle, hint=T.hint.port_power)
        self.power.grid(row=0, column=0, padx=px(12, 10), pady=px(10, 0))

        # Адрес по центру кнопки питания; строка таймера появляется, когда в ней есть что показать.
        head = frame(self)
        head.grid(row=0, column=1, sticky="ew", padx=px(0, 6), pady=px(10, 0))
        top = frame(head)
        top.pack(fill="x")
        unbind = button(top, T.ports.unbind, self.on_remove, "tool")
        unbind.configure(padding=px(10, 3, 10, 4))
        unbind.pack(side="right")
        label(top, f"{self.ctrl.store.settings.listen}:{b.port}", 11, bold=True).pack(side="left")
        copy = button(top, T.ports.copy, self.on_copy, hint=T.hint.copy)
        copy.configure(padding=px(10, 3, 10, 4))
        copy.pack(side="left", padx=px(8, 0))

        self.info = frame(head)
        self.timer = label(self.info, "", 10, ACCENT)
        self.timer.pack(side="left")
        self.traffic = label(self.info, "", 9, MUTED)
        self.traffic.pack(side="left", padx=px(10, 0))
        self.ping = label(self.info, "", 10, MUTED)
        self.ping.pack(side="right", padx=px(0, 6))

        # Сервер слева, подписка по центру, статус справа.
        cc, name = split_flag(srv.name) if srv else ("", b.server_name or T.ports.no_server)
        line = frame(self)
        line.grid(row=1, column=0, columnspan=2, sticky="ew", padx=px(12), pady=px(8, 0))
        for i, weight in enumerate((2, 1, 1)):
            line.columnconfigure(i, weight=weight)
        server = frame(line)
        server.grid(row=0, column=0, sticky="ew")
        label(server, image=flag(cc)).pack(side="left", padx=px(0, 6))  # без флага — заглушка: высота та же
        Line(server, name + ("" if srv or not b.server_name else T.ports.missing),
             color=TEXT if srv else RED).pack(side="left", fill="x", expand=True)
        group = Line(line, group_title(self.ctrl, b.sub_id), 9, MUTED)
        group.configure(anchor="center")
        group.grid(row=0, column=1, sticky="ew", padx=px(6))
        self.status = Line(line, "", 9)
        self.status.configure(anchor="e")
        self.status.grid(row=0, column=2, sticky="ew")

        bar = frame(self)
        bar.grid(row=2, column=0, columnspan=2, sticky="ew", padx=px(10), pady=px(8, 10))
        actions = ((T.ports.ping, self.on_ping, "ping"), (T.ports.change, self.on_change_port, ""))
        for i, (text, on_action, icon) in enumerate(actions):
            bar.columnconfigure(i, weight=1, uniform="actions")
            button(bar, text, on_action, "", icon).grid(row=0, column=i, sticky="ew", padx=px(3 if i else 0, 0))
        bind_tree(self, "<Button-1>", self.on_click)
        bind_tree(self, "<Button-3>", self.on_menu)

    def refresh(self) -> None:
        text, color = binding_status(self.ctrl, self.binding)
        self.status.show(text, MUTED if color == GREY else color)
        st = self.ctrl.ports.stats.get(self.binding.port)
        speed = T.ports.traffic.format(up=fmt_speed(st["up"]), down=fmt_speed(st["down"])) if st else ""
        self.traffic.configure(text=speed if color == GREEN else "")
        since = self.panel._since.get(self.binding.id)
        self.timer.configure(text=fmt_clock(time.monotonic() - since) if since else "")
        self.power.show(ACCENT if since else color, bool(since))
        edge = ACCENT if self.binding.id in self.panel._win.subs.targets() else PANEL
        self.configure(highlightbackground=edge, highlightcolor=edge)
        ptxt, pcolor = ping_text(self.ctrl.pings.ms.get(self.server_id, False))
        self.ping.configure(text=ptxt, fg=pcolor)
        if since or ptxt:
            self.info.pack(fill="x")
        else:
            self.info.pack_forget()

    # --- обработчики ---

    def on_toggle(self) -> None:
        if self.binding.server_id:
            self.ctrl.set_enabled(self.binding.id, not self.binding.enabled)

    def on_click(self, _e=None) -> None:
        self.panel._win.subs.select_target(self.binding)

    def on_copy(self) -> None:
        self.panel._win.on_copy(f"socks5://127.0.0.1:{self.binding.port}")

    def on_ping(self) -> None:
        self.ctrl.ping_binding(self.binding.id)

    def on_remove(self) -> None:
        self.panel._on_remove(self.binding)

    def on_change_port(self) -> None:
        self.panel._on_change_port(self.binding)

    def on_menu(self, _e=None) -> None:
        self.panel.on_binding_menu(self.binding)


class PortsPanel(tk.Frame):
    def __init__(self, master, win: "MainWindow") -> None:
        super().__init__(master, bg=PANEL, width=px(420))
        self._win = win
        self._cards: dict[str, _PortCard] = {}
        self._since: dict[str, float] = {}  # id привязки → time.monotonic() перехода в «работает»
        self._build()
        self.after(1000, self._on_tick)

    # --- построение ---

    def _build(self) -> None:
        self.pack_propagate(False)
        header(self, T.ports.title).pack(fill="x", padx=px(18), pady=px(16, 4))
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
        self._empty = label(self._box.body, T.ports.empty, 10, MUTED, justify="left", wraplength=px(360))

    def rebuild(self) -> None:
        for c in self._cards.values():
            c.destroy()
        self._cards.clear()
        self._empty.pack_forget()
        self._track()
        for b in sorted(self._win.ctrl.store.bindings, key=lambda x: x.port):
            card = _PortCard(self._box.body, self, b)
            card.pack(fill="x", pady=px(0, 8), padx=px(0, 8))
            self._cards[b.id] = card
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
        running = {b.id for b in ctrl.store.bindings if binding_status(ctrl, b)[1] == GREEN}
        self._since = {bid: self._since.get(bid, now) for bid in running}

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

    def _on_toggle(self, b: Binding) -> None:
        self._win.ctrl.set_enabled(b.id, not b.enabled)

    def _on_remove(self, b: Binding) -> None:
        self._win.ctrl.remove_binding(b.id)

    def _on_change_port(self, b: Binding) -> None:
        PortDialog(self._win, b.port, lambda port: self._on_set_port(b, port))

    def _on_set_port(self, b: Binding, port: int) -> str:
        return self._win.ctrl.set_port(b.id, port)

    def on_binding_menu(self, b: Binding) -> None:
        """Меню порта: у карточки и у чипа в заголовке подписки."""
        socks, http = f"socks5://127.0.0.1:{b.port}", f"http://127.0.0.1:{b.port}"
        popup(self, [
            (T.ports.menu_disable if b.enabled else T.ports.menu_enable, lambda: self._on_toggle(b)),
            (T.ports.menu_change, lambda: self._on_change_port(b)),
            (T.ports.menu_copy.format(url=socks), lambda: self._win.on_copy(socks)),
            (T.ports.menu_copy.format(url=http), lambda: self._win.on_copy(http)),
            "-",
            (T.ports.menu_remove, lambda: self._on_remove(b)),
        ])
