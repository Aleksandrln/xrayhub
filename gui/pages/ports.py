"""Панель «Порты»: карточка на каждую привязку и строка состояния ядра."""
from __future__ import annotations

import tkinter as tk
from typing import TYPE_CHECKING

from app.models import Binding
from gui.dialogs import PortDialog
from gui.kit.flags import flag
from gui.kit.texts import T
from gui.kit.theme import (CARD, GREEN, GREY, MUTED, PANEL, RED, TEXT, YELLOW, fmt_speed, ping_text, px,
                           split_flag)
from gui.kit.widgets import ScrollFrame, bind_tree, button, frame, header, label, popup, switch
from gui.present import binding_status, group_title

if TYPE_CHECKING:
    from gui.window import MainWindow


class _PortCard(tk.Frame):
    def __init__(self, master, panel: "PortsPanel", b: Binding) -> None:
        super().__init__(master, bg=CARD)
        self.panel, self.binding = panel, b
        self.ctrl = panel._win.ctrl
        srv = self.ctrl.store.resolve(b)
        self.server_id = srv.id if srv else ""
        self.build(srv)
        self.refresh()

    def build(self, srv) -> None:
        b = self.binding
        top = frame(self)
        top.pack(fill="x", padx=px(12), pady=px(10, 0))
        self.dot = label(top, "●")
        self.dot.pack(side="left")
        label(top, f"{self.ctrl.store.settings.listen}:{b.port}", 11, bold=True).pack(side="left", padx=px(6))
        self.enabled = tk.BooleanVar(value=b.enabled)
        sw = switch(top, self.enabled, self.on_toggle)
        if not b.server_id:
            sw.state(["disabled"])
        sw.pack(side="right")

        cc, name = split_flag(srv.name) if srv else ("", b.server_name or T.ports.no_server)
        line = frame(self)
        line.pack(fill="x", padx=px(12), pady=px(4, 0))
        if cc:
            label(line, image=flag(cc)).pack(side="left", padx=px(0, 6))
        label(line, name + ("" if srv or not b.server_name else T.ports.missing), 9, TEXT if srv else RED,
              anchor="w").pack(side="left", fill="x")
        label(self, group_title(self.ctrl, b.sub_id), 8, MUTED, anchor="w").pack(fill="x", padx=px(12))

        self.status = label(self, "", 8, MUTED, anchor="w", justify="left", wraplength=px(280))
        self.status.pack(fill="x", padx=px(12), pady=px(4, 0))

        bar = frame(self)
        bar.pack(fill="x", padx=px(8), pady=px(4, 8))
        button(bar, T.ports.copy, self.on_copy, "tool").pack(side="left")
        button(bar, T.ports.ping, self.on_ping, "tool").pack(side="left")
        self.ping = label(bar, "", 9, MUTED)
        self.ping.pack(side="left", padx=px(2))
        button(bar, T.ports.remove, self.on_remove, "tool").pack(side="right")
        button(bar, T.ports.change, self.on_change_port, "tool").pack(side="right")
        bind_tree(self, "<Button-3>", self.on_menu)

    def refresh(self) -> None:
        text, color = binding_status(self.ctrl, self.binding)
        self.dot.configure(fg=color)
        st = self.ctrl.stats.get(self.binding.port)
        if st and color == GREEN:
            text += T.ports.traffic.format(up=fmt_speed(st["up"]), down=fmt_speed(st["down"]))
        self.status.configure(text=text, fg=color if color in (RED, YELLOW) else MUTED)
        ptxt, pcolor = ping_text(self.ctrl.pings.get(self.server_id, False))
        self.ping.configure(text=ptxt, fg=pcolor)

    # --- обработчики ---

    def on_toggle(self) -> None:
        self.ctrl.set_enabled(self.binding.id, self.enabled.get())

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
        super().__init__(master, bg=PANEL, width=px(340))
        self._win = win
        self._cards: dict[str, _PortCard] = {}
        self._build()

    # --- построение ---

    def _build(self) -> None:
        self.pack_propagate(False)
        header(self, T.ports.title, (T.ports.start_all, self._on_start_all),
               (T.ports.stop_all, self._on_stop_all)).pack(fill="x", padx=px(14), pady=px(16, 8))
        self._box = ScrollFrame(self)
        self._box.pack(fill="both", expand=True, padx=px(8, 0))
        self._empty = label(self._box.body, T.ports.empty, 9, MUTED, justify="left", wraplength=px(280))
        core_bar = frame(self, CARD)
        core_bar.pack(fill="x", side="bottom")
        tun_bar = frame(self, CARD)
        tun_bar.pack(fill="x", side="bottom", pady=px(0, 1))
        self._tun_dot = label(tun_bar, "●", color=GREY)
        self._tun_dot.pack(side="left", padx=px(12, 4), pady=px(8))
        self._tun_lbl = label(tun_bar, "", 9, MUTED, anchor="w", justify="left", wraplength=px(230))
        self._tun_lbl.pack(side="left", fill="x", expand=True)
        self._routing = tk.BooleanVar()
        switch(tun_bar, self._routing, self._on_routing).pack(side="right", padx=px(8))
        self._core_dot = label(core_bar, "●", color=GREY)
        self._core_dot.pack(side="left", padx=px(12, 4), pady=px(10))
        self._core_lbl = label(core_bar, T.core.stopped, 9, MUTED, anchor="w", justify="left", wraplength=px(250))
        self._core_lbl.pack(side="left", fill="x", expand=True)
        button(core_bar, T.ports.restart_core, self._on_restart_core, "tool").pack(side="right", padx=px(8))

    def rebuild(self) -> None:
        for c in self._cards.values():
            c.destroy()
        self._cards.clear()
        self._empty.pack_forget()
        for b in sorted(self._win.ctrl.store.bindings, key=lambda x: x.port):
            card = _PortCard(self._box.body, self, b)
            card.pack(fill="x", pady=px(0, 8), padx=px(0, 8))
            self._cards[b.id] = card
        if not self._cards:
            self._empty.pack(anchor="w", pady=px(10), padx=px(6))

    def refresh(self) -> None:
        for c in self._cards.values():
            c.refresh()

    def show_core(self, text: str, color: str) -> None:
        self._core_dot.configure(fg=color)
        self._core_lbl.configure(text=text)

    def show_tun(self, text: str, color: str) -> None:
        """Строка маршрутизации (sing-box) рядом со статусом ядра."""
        self._routing.set(self._win.ctrl.store.settings.routing_enabled)
        self._tun_dot.configure(fg=color)
        self._tun_lbl.configure(text=f"{T.tun.routing}: {text}")

    # --- обработчики ---

    def _on_start_all(self) -> None:
        self._win.ctrl.set_all(True)

    def _on_stop_all(self) -> None:
        self._win.ctrl.set_all(False)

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
