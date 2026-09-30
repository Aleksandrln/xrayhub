"""Панель «Порты»: таблица привязок «порт → сервер»."""
from __future__ import annotations

from tkinter import ttk
from typing import TYPE_CHECKING

from app.models import Binding
from gui.dialogs import PortDialog
from gui.kit.flags import flag
from gui.kit.texts import T
from gui.kit.widgets import popup, px, scrolled
from gui.present import binding_status, ping_text, split_flag

if TYPE_CHECKING:
    from gui.window import MainWindow

class PortsPanel(ttk.Frame):
    def __init__(self, master, win: "MainWindow") -> None:
        super().__init__(master, padding=(px(12), 0, 0, 0))
        self._win = win
        self._build()

    # --- построение ---

    def _build(self) -> None:
        ttk.Label(self, text=T.ports.title, font="TkCaptionFont").pack(anchor="w", pady=px(0, 8))
        self._core = ttk.Label(self, justify="center", anchor="center")
        self._core.pack(side="bottom", fill="x", pady=px(8, 0))
        bar = ttk.Frame(self)
        bar.pack(side="bottom", fill="x", pady=px(6, 0))
        ttk.Button(bar, text=T.ports.ping_all, command=self._on_ping_all).pack(side="left", fill="x", expand=True)
        ttk.Button(bar, text=T.ports.restart_core, command=self._on_restart_core).pack(
            side="left", fill="x", expand=True, padx=px(6, 0))
        self._power = ttk.Button(self, command=self._on_power, default="active")
        self._power.pack(side="bottom", fill="x", ipady=px(8), pady=px(8, 0))
        box, self._tree = scrolled(self, ttk.Treeview, columns=("ping",), show="tree", style="List.Treeview")
        box.pack(fill="both", expand=True)
        t = self._tree
        t.column("#0", width=px(260))
        t.column("ping", width=px(70), stretch=False)
        t.bind("<Double-Button-1>", self._on_toggle_selected)
        t.bind("<Return>", self._on_toggle_selected)
        t.bind("<Button-3>", self._on_menu)

    def rebuild(self) -> None:
        selected = self._tree.selection()
        self._tree.delete(*self._tree.get_children())
        for b in sorted(self._win.ctrl.store.bindings, key=lambda x: x.port):
            self._tree.insert("", "end", iid=b.id)
        self._tree.selection_set([i for i in selected if self._tree.exists(i)])
        self.refresh()

    def refresh(self) -> None:
        ctrl = self._win.ctrl
        listen = ctrl.store.settings.listen
        for b in ctrl.store.bindings:
            if not self._tree.exists(b.id):
                continue
            srv = ctrl.store.resolve(b)
            cc, name = split_flag(srv.name if srv else b.server_name)
            if not srv and name:
                name += T.ports.missing
            ping = ping_text(ctrl.pings.get(srv.id, False)) if srv else ""
            self._tree.item(b.id, text=f"{listen}:{b.port}  ·  {name}\n{binding_status(ctrl, b)}",
                            image=flag(cc), values=(ping,))
        on = any(b.enabled for b in ctrl.store.bindings)
        self._power.configure(text=T.ports.stop_all if on else T.ports.start_all)

    def show_core(self, text: str) -> None:
        self._core.configure(text=text)

    def selected(self) -> Binding | None:
        sel = self._tree.selection()
        return self._win.ctrl.store.binding(sel[0]) if sel else None

    # --- обработчики ---

    def _on_power(self) -> None:
        ctrl = self._win.ctrl
        ctrl.set_all(not any(b.enabled for b in ctrl.store.bindings))

    def _on_ping_all(self) -> None:
        for b in self._win.ctrl.store.bindings:
            self._on_ping(b)

    def _on_restart_core(self) -> None:
        self._win.ctrl.restart_core()

    def _on_toggle_selected(self, _e=None) -> None:
        if b := self.selected():
            self._on_toggle(b)

    def _on_menu(self, e) -> None:
        if row := self._tree.identify_row(e.y):
            self._tree.selection_set(row)
            self._on_binding_menu(self._win.ctrl.store.binding(row))

    def _on_toggle(self, b: Binding) -> None:
        if b.server_id:
            self._win.ctrl.set_enabled(b.id, not b.enabled)

    def _on_ping(self, b: Binding) -> None:
        self._win.ctrl.ping_binding(b.id)

    def _on_remove(self, b: Binding) -> None:
        self._win.ctrl.remove_binding(b.id)

    def _on_change_port(self, b: Binding) -> None:
        PortDialog(self._win, b.port, lambda port: self._on_set_port(b, port))

    def _on_set_port(self, b: Binding, port: int) -> str:
        return self._win.ctrl.set_port(b.id, port)

    def _on_binding_menu(self, b: Binding) -> None:
        socks, http = f"socks5://127.0.0.1:{b.port}", f"http://127.0.0.1:{b.port}"
        popup(self, [
            (T.ports.menu_disable if b.enabled else T.ports.menu_enable, lambda: self._on_toggle(b)),
            (T.ports.menu_change, lambda: self._on_change_port(b)),
            (T.ports.menu_ping, lambda: self._on_ping(b)),
            (T.ports.menu_copy.format(url=socks), lambda: self._win.on_copy(socks)),
            (T.ports.menu_copy.format(url=http), lambda: self._win.on_copy(http)),
            "-",
            (T.ports.menu_remove, lambda: self._on_remove(b)),
        ])
