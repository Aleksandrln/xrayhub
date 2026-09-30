"""Панель «Порты»: таблица привязок «порт → сервер»."""
from __future__ import annotations

from tkinter import ttk
from typing import TYPE_CHECKING

from app.models import Binding
from gui.dialogs import PortDialog
from gui.kit.texts import T
from gui.kit.widgets import popup, px, scrolled, toolbar
from gui.present import binding_status, group_title, ping_text, server_name

if TYPE_CHECKING:
    from gui.window import MainWindow

# (колонка, заголовок, ширина, растягивается)
_COLUMNS = (("port", T.ports.col_port, 110, False), ("server", T.ports.col_server, 150, True),
            ("sub", T.ports.col_sub, 100, False), ("status", T.ports.col_status, 100, True),
            ("ping", T.ports.col_ping, 60, False))


class PortsPanel(ttk.Frame):
    def __init__(self, master, win: "MainWindow") -> None:
        super().__init__(master, padding=(px(6), 0, 0, 0))
        self._win = win
        self._build()

    # --- построение ---

    def _build(self) -> None:
        head = ttk.Frame(self)
        head.pack(fill="x", pady=px(0, 6))
        ttk.Label(head, text=T.ports.title).pack(side="left", padx=px(0, 12))
        toolbar(head, (T.ports.start_all, self._on_start_all), (T.ports.stop_all, self._on_stop_all),
                (T.ports.restart_core, self._on_restart_core)).pack(side="left")
        box, self._tree = scrolled(self, ttk.Treeview, columns=[c[0] for c in _COLUMNS], show="headings",
                                   height=5)
        box.pack(fill="both", expand=True)
        t = self._tree
        for col, text, width, stretch in _COLUMNS:
            t.heading(col, text=text, anchor="w")
            t.column(col, width=px(width), stretch=stretch)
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
            name = server_name(srv.name) if srv else b.server_name + T.ports.missing if b.server_name else ""
            ping = ping_text(ctrl.pings.get(srv.id, False)) if srv else ""
            self._tree.item(b.id, values=(f"{listen}:{b.port}", name, group_title(ctrl, b.sub_id),
                                          binding_status(ctrl, b), ping))

    def selected(self) -> Binding | None:
        sel = self._tree.selection()
        return self._win.ctrl.store.binding(sel[0]) if sel else None

    # --- обработчики ---

    def _on_start_all(self) -> None:
        self._win.ctrl.set_all(True)

    def _on_stop_all(self) -> None:
        self._win.ctrl.set_all(False)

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
