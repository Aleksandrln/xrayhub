"""Экран «Подписки»: секция на каждую подписку, строки серверов, чипы портов в заголовке."""
from __future__ import annotations

import tkinter as tk
from typing import TYPE_CHECKING

import customtkinter as ctk

from xrayhub.servers.links import Server
from xrayhub.store import MANUAL, Binding
from .theme import (ACCENT, BADGE, BG, BORDER, CARD, MUTED, PANEL, ROW_ACTIVE, ROW_HOVER, TEXT, font,
                    ping_text, split_flag)

if TYPE_CHECKING:
    from .window import MainWindow


def bind_tree(widget: tk.Misc, seq: str, fn) -> None:
    widget.bind(seq, fn, add="+")
    for child in widget.winfo_children():
        bind_tree(child, seq, fn)


class _ServerRow(tk.Frame):
    def __init__(self, master, section: "GroupSection", server: Server) -> None:
        super().__init__(master, bg=CARD, cursor="hand2")
        self.section, self.server = section, server
        self.active = False
        self.hover = False

        self.bar = tk.Frame(self, bg=CARD, width=3)
        self.bar.pack(side="left", fill="y")
        cc, name = split_flag(server.name)
        self.badge = tk.Label(self, text=cc or "•", width=3, bg=BADGE, fg=TEXT, font=font(8, "bold"))
        self.badge.pack(side="left", padx=(10, 10), pady=10)
        self.ping = tk.Label(self, text="", width=8, anchor="e", bg=CARD, fg=MUTED, font=font(9))
        self.ping.pack(side="right", padx=(4, 12))
        self.ports = tk.Label(self, text="", bg=CARD, fg=ACCENT, font=font(8, "bold"))
        self.ports.pack(side="right")
        mid = tk.Frame(self, bg=CARD)
        mid.pack(side="left", fill="x", expand=True, pady=6)
        self.name = tk.Label(mid, text=name or server.name, anchor="w", bg=CARD, fg=TEXT, font=font(10))
        self.name.pack(fill="x")
        self.sub = tk.Label(mid, text=server.label, anchor="w", bg=CARD, fg=MUTED, font=font(8))
        self.sub.pack(fill="x")
        self._paintable = [self, mid, self.name, self.sub, self.ping, self.ports]

        bind_tree(self, "<Button-1>", lambda _e: section._on_row_click(server))
        bind_tree(self, "<Button-3>", lambda e: section._on_row_menu(server, e))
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
        super().__init__(master, bg=BADGE, cursor="hand2", highlightthickness=2)
        self.binding = b
        self.dot = tk.Label(self, text="●", bg=BADGE, font=font(9))
        self.dot.pack(side="left", padx=(8, 2), pady=2)
        self.label = tk.Label(self, text=str(b.port), bg=BADGE, fg=TEXT, font=font(9, "bold"))
        self.label.pack(side="left", padx=(0, 8))
        bind_tree(self, "<Button-1>", lambda _e: section._select_target(b.id))
        bind_tree(self, "<Double-Button-1>", lambda _e: section._win.ctrl.set_enabled(b.id, not b.enabled))
        bind_tree(self, "<Button-3>", lambda e: section._win.binding_menu(b, e))

    def set_look(self, selected: bool, color: str) -> None:
        self.configure(highlightbackground=ACCENT if selected else PANEL, highlightcolor=ACCENT if selected else PANEL)
        self.dot.configure(fg=color)


class GroupSection(tk.Frame):
    def __init__(self, master, win: "MainWindow", sub_id: str, title: str) -> None:
        super().__init__(master, bg=BG)
        self._win, self._sub_id, self._caption = win, sub_id, title
        self._rows: dict[str, _ServerRow] = {}
        self._chips: dict[str, _PortChip] = {}
        self._target: str | None = None
        self._collapsed = sub_id in win.ctrl.store.collapsed

        head = tk.Frame(self, bg=PANEL)
        head.pack(fill="x")
        self._arrow = tk.Label(head, text="▸" if self._collapsed else "▾", bg=PANEL, fg=MUTED, font=font(11), cursor="hand2")
        self._arrow.pack(side="left", padx=(10, 4), pady=8)
        self._title_lbl = tk.Label(head, text=title, bg=PANEL, fg=TEXT, font=font(11, "bold"), cursor="hand2")
        self._title_lbl.pack(side="left")
        self._count_lbl = tk.Label(head, text="", bg=PANEL, fg=MUTED, font=font(9))
        self._count_lbl.pack(side="left", padx=8)
        for w in (self._arrow, self._title_lbl, self._count_lbl):
            w.bind("<Button-1>", lambda _e: self._toggle())

        btn = dict(width=30, height=26, fg_color="transparent", hover_color=ROW_HOVER, text_color=TEXT, font=font(11))
        ctk.CTkButton(head, text="⋯", command=self._menu, **btn).pack(side="right", padx=(0, 6))
        if sub_id != MANUAL:
            ctk.CTkButton(head, text="↻", command=lambda: win.ctrl.refresh(sub_id), **btn).pack(side="right")
        ctk.CTkButton(head, text="⚡", command=self._ping_all, **btn).pack(side="right")
        ctk.CTkButton(head, text="+ порт", width=64, height=26, fg_color="transparent", hover_color=ROW_HOVER,
                      border_width=1, border_color=BORDER, font=font(9),
                      command=self._add_port).pack(side="right", padx=6)
        self._chip_box = tk.Frame(head, bg=PANEL)
        self._chip_box.pack(side="right", padx=4)

        self._body = tk.Frame(self, bg=CARD)
        self._body.pack(fill="x")
        self._empty = tk.Label(self._body, text="", bg=CARD, fg=MUTED, font=font(9), pady=10)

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
        self._count_lbl.configure(text=f"{len(shown)}" if not q else f"{len(shown)} из {len(servers)}")
        # Frame, из которого удалили все дочерние виджеты, сохраняет прежнюю высоту — прячем его целиком.
        if self._collapsed:
            self._body.pack_forget()
        else:
            self._body.pack(fill="x")
            for s in shown:
                row = _ServerRow(self._body, self, s)
                row.pack(fill="x")
                tk.Frame(self._body, bg=BORDER, height=1).pack(fill="x")
                self._rows[s.id] = row
            if not shown:
                self._empty.configure(text="Нет серверов — обновите подписку" if not q else "Ничего не найдено")
                self._empty.pack(fill="x")
        self.refresh_bindings()

    def _toggle(self) -> None:
        self._collapsed = not self._collapsed
        self._arrow.configure(text="▸" if self._collapsed else "▾")
        self._win.ctrl.set_collapsed(self._sub_id, self._collapsed)
        self.rebuild(self._win.query)

    def set_busy(self, busy: bool) -> None:
        self._title_lbl.configure(text=self._caption + ("  · обновление…" if busy else ""))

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
                c.pack(side="left", padx=2)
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

    def _on_row_menu(self, server: Server, event) -> None:
        m = tk.Menu(self, tearoff=False)
        target = self._win.ctrl.store.binding(self._target) if self._target else None
        if target:
            m.add_command(label=f"Подключить на порт {target.port}", command=lambda: self._on_row_click(server))
        m.add_command(label="Открыть на новом порту", command=lambda: self._add_port(server))
        m.add_command(label="Проверить пинг", command=lambda: self._win.ctrl.ping([server]))
        if not server.is_json:
            m.add_command(label="Копировать ссылку", command=lambda: self._win.copy(server.raw))
        if self._sub_id == MANUAL:
            m.add_separator()
            m.add_command(label="Удалить", command=lambda: self._win.ctrl.remove_manual_server(server.id))
        m.tk_popup(event.x_root, event.y_root)

    def _menu(self) -> None:
        m = tk.Menu(self, tearoff=False)
        if self._sub_id == MANUAL:
            m.add_command(label="Добавить ссылки…", command=self._win.add_links)
        else:
            sub = self._win.ctrl.store.subscription(self._sub_id)
            m.add_command(label="Обновить", command=lambda: self._win.ctrl.refresh(self._sub_id))
            m.add_command(label="Изменить…", command=lambda: self._win.edit_subscription(sub))
            m.add_command(label="Копировать ссылку подписки", command=lambda: self._win.copy(sub.url))
            m.add_separator()
            m.add_command(label="Удалить подписку", command=lambda: self._win.delete_subscription(sub))
        x, y = self.winfo_pointerxy()
        m.tk_popup(x, y)

