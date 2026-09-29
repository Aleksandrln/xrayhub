"""Экран «Подписки»: секция на каждую подписку, строки серверов, чипы портов в заголовке."""
from __future__ import annotations

import tkinter as tk
from typing import TYPE_CHECKING

from servers.links import Server
from store import MANUAL, Binding
from .texts import T
from .theme import ACCENT, BADGE, BG, BORDER, CARD, MUTED, PANEL, ROW_ACTIVE, ROW_HOVER, ping_text, px, split_flag
from .widgets import bind_tree, button, frame, label, popup

if TYPE_CHECKING:
    from .window import MainWindow


class _ServerRow(tk.Frame):
    def __init__(self, master, section: "GroupSection", server: Server) -> None:
        super().__init__(master, bg=CARD, cursor="hand2")
        self.section, self.server = section, server
        self.active = False
        self.hover = False

        self.bar = frame(self, width=px(3))
        self.bar.pack(side="left", fill="y")
        cc, name = split_flag(server.name)
        label(self, cc or "•", 8, bold=True, width=3, bg=BADGE).pack(side="left", padx=px(10), pady=px(10))
        self.ping = label(self, "", 9, MUTED, width=8, anchor="e")
        self.ping.pack(side="right", padx=px(4, 12))
        self.ports = label(self, "", 8, ACCENT, bold=True)
        self.ports.pack(side="right")
        mid = frame(self)
        mid.pack(side="left", fill="x", expand=True, pady=px(6))
        self.name = label(mid, name or server.name, anchor="w")
        self.name.pack(fill="x")
        self.sub = label(mid, server.label, 8, MUTED, anchor="w")
        self.sub.pack(fill="x")
        self._paintable = [self, mid, self.name, self.sub, self.ping, self.ports]

        bind_tree(self, "<Button-1>", lambda _e: section._on_row_click(server))
        bind_tree(self, "<Button-3>", lambda _e: section._on_row_menu(server))
        bind_tree(self, "<Enter>", lambda _e: self._set_hover(True))
        bind_tree(self, "<Leave>", lambda _e: self._set_hover(False))

    def _set_hover(self, on: bool) -> None:
        self.hover = on
        self._paint()

    def _paint(self) -> None:
        bg = ROW_ACTIVE if self.active else ROW_HOVER if self.hover else CARD
        for w in self._paintable:
            w.configure(bg=bg)
        self.bar.configure(bg=ACCENT if self.active else bg)

    def set_state(self, active: bool, ports: list[int], ping) -> None:
        self.active = active
        self.ports.configure(text="  ".join(f"⇄{p}" for p in ports))
        txt, color = ping_text(ping)
        self.ping.configure(text=txt, fg=color)
        self._paint()


class _PortChip(tk.Frame):
    """Порт в заголовке секции. Выбранный чип — цель, куда уходит клик по серверу."""

    def __init__(self, master, section: "GroupSection", b: Binding) -> None:
        super().__init__(master, bg=BADGE, cursor="hand2", highlightthickness=px(2))
        self.binding = b
        self.dot = label(self, "●", 9)
        self.dot.pack(side="left", padx=px(8, 2), pady=px(2))
        self.label = label(self, str(b.port), 9, bold=True)
        self.label.pack(side="left", padx=px(0, 8))
        bind_tree(self, "<Button-1>", lambda _e: section._select_target(b.id))
        bind_tree(self, "<Double-Button-1>", lambda _e: section._win.ctrl.set_enabled(b.id, not b.enabled))
        bind_tree(self, "<Button-3>", lambda _e: section._win.binding_menu(b))

    def set_look(self, selected: bool, color: str) -> None:
        self.configure(highlightbackground=ACCENT if selected else PANEL, highlightcolor=ACCENT if selected else PANEL)
        self.dot.configure(fg=color)


class GroupSection(tk.Frame):
    def __init__(self, master, win: "MainWindow", sub_id: str) -> None:
        super().__init__(master, bg=BG)
        self._win, self._sub_id, self._caption = win, sub_id, win.group_title(sub_id)
        self._rows: dict[str, _ServerRow] = {}
        self._chips: dict[str, _PortChip] = {}
        self._target: str | None = None
        self._collapsed = sub_id in win.ctrl.store.collapsed

        head = frame(self, PANEL)
        head.pack(fill="x")
        self._arrow = label(head, "▸" if self._collapsed else "▾", 11, MUTED, cursor="hand2")
        self._arrow.pack(side="left", padx=px(10, 4), pady=px(8))
        self._title_lbl = label(head, self._caption, 11, bold=True, cursor="hand2")
        self._title_lbl.pack(side="left")
        self._count_lbl = label(head, "", 9, MUTED)
        self._count_lbl.pack(side="left", padx=px(8))
        for w in (self._arrow, self._title_lbl, self._count_lbl):
            w.bind("<Button-1>", lambda _e: self._toggle())

        button(head, T.group.menu, self._menu, "tool").pack(side="right", padx=px(0, 6))
        if sub_id != MANUAL:
            button(head, T.group.refresh, lambda: win.ctrl.refresh(sub_id), "tool").pack(side="right")
        button(head, T.group.ping, self._ping_all, "tool").pack(side="right")
        button(head, T.group.add_port, self._add_port).pack(side="right", padx=px(6))
        self._chip_box = frame(head)
        self._chip_box.pack(side="right", padx=px(4))

        self._body = frame(self, CARD)
        self._body.pack(fill="x")
        self._empty = label(self._body, "", 9, MUTED, pady=px(10))

    # --- построение ---

    def rebuild(self, query: str = "") -> None:
        for w in self._body.winfo_children():
            if w is not self._empty:
                w.destroy()
        self._rows.clear()
        self._empty.pack_forget()
        servers = self._win.ctrl.store.servers.get(self._sub_id, [])
        q = query.lower()
        shown = [s for s in servers if q in s.name.lower()] if q else servers
        self._count_lbl.configure(text=T.group.count.format(shown=len(shown), total=len(servers)) if q
                                  else str(len(shown)))
        # Frame, из которого удалили все дочерние виджеты, сохраняет прежнюю высоту — прячем его целиком.
        if self._collapsed:
            self._body.pack_forget()
        else:
            self._body.pack(fill="x")
            for s in shown:
                row = _ServerRow(self._body, self, s)
                row.pack(fill="x")
                frame(self._body, BORDER, height=1).pack(fill="x")
                self._rows[s.id] = row
            if not shown:
                self._empty.configure(text=T.group.not_found if q else T.group.no_servers)
                self._empty.pack(fill="x")
        self.refresh_bindings()

    def _toggle(self) -> None:
        self._collapsed = not self._collapsed
        self._arrow.configure(text="▸" if self._collapsed else "▾")
        self._win.ctrl.set_collapsed(self._sub_id, self._collapsed)
        self.rebuild(self._win.query)

    def set_busy(self, busy: bool) -> None:
        self._title_lbl.configure(text=self._caption + (T.group.busy if busy else ""))

    def refresh_bindings(self) -> None:
        store = self._win.ctrl.store
        bindings = store.bindings_of(self._sub_id)
        ids = [b.id for b in bindings]
        if self._target not in ids:
            self._target = ids[0] if ids else None
        if list(self._chips) != ids:
            for c in self._chips.values():
                c.destroy()
            self._chips = {b.id: _PortChip(self._chip_box, self, b) for b in bindings}
            for c in self._chips.values():
                c.pack(side="left", padx=px(2))
        for b in bindings:
            chip = self._chips[b.id]
            chip.binding = b
            chip.label.configure(text=str(b.port))
            chip.set_look(b.id == self._target, self._win.binding_color(b))
        self._refresh_rows()

    def _refresh_rows(self) -> None:
        store, pings = self._win.ctrl.store, self._win.ctrl.pings
        by_server: dict[str, list[int]] = {}
        for b in store.bindings_of(self._sub_id):
            if b.enabled and (srv := store.resolve(b)):
                by_server.setdefault(srv.id, []).append(b.port)
        target = store.binding(self._target) if self._target else None
        for sid, row in self._rows.items():
            row.set_state(bool(target and target.server_id == sid), by_server.get(sid, []), pings.get(sid, False))

    def update_ping(self, server_id: str) -> None:
        if row := self._rows.get(server_id):
            txt, color = ping_text(self._win.ctrl.pings.get(server_id, False))
            row.ping.configure(text=txt, fg=color)

    # --- действия ---

    def _select_target(self, binding_id: str) -> None:
        self._target = binding_id
        self.refresh_bindings()

    def _on_row_click(self, server: Server) -> None:
        if self._target:
            self._win.ctrl.assign(self._target, server)
        else:
            self._target = self._win.ctrl.add_binding(self._sub_id, server).id

    def _add_port(self, server: Server | None = None) -> None:
        self._target = self._win.ctrl.add_binding(self._sub_id, server).id

    def _ping_all(self) -> None:
        servers = self._win.ctrl.store.servers.get(self._sub_id, [])
        if self._win.query:
            servers = [s for s in servers if self._win.query.lower() in s.name.lower()]
        self._win.ctrl.ping(servers)

    def _on_row_menu(self, server: Server) -> None:
        win = self._win
        target = win.ctrl.store.binding(self._target) if self._target else None
        manual = self._sub_id == MANUAL
        popup(self, [
            target and (T.group.connect.format(port=target.port), lambda: self._on_row_click(server)),
            (T.group.open_new, lambda: self._add_port(server)),
            (T.group.check_ping, lambda: win.ctrl.ping([server])),
            not server.is_json and (T.group.copy_link, lambda: win.copy(server.raw)),
            manual and "-",
            manual and (T.group.delete, lambda: win.ctrl.remove_manual_server(server.id)),
        ])

    def _menu(self) -> None:
        win = self._win
        if self._sub_id == MANUAL:
            popup(self, [(T.group.menu_add_links, win.add_links)])
            return
        sub = win.ctrl.store.subscription(self._sub_id)
        popup(self, [
            (T.group.menu_refresh, lambda: win.ctrl.refresh(self._sub_id)),
            (T.group.menu_edit, lambda: win.edit_subscription(sub)),
            (T.group.menu_copy_url, lambda: win.copy(sub.url)),
            "-",
            (T.group.menu_delete, lambda: win.delete_subscription(sub)),
        ])
