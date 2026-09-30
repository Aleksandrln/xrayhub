"""Экран «Подписки»: поиск и дерево «подписка → серверы»."""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from typing import TYPE_CHECKING

from app.models import Binding, Subscription
from app.store import MANUAL
from common.parser.models import Server
from gui.dialogs import LinksDialog, SubscriptionDialog
from gui.kit.flags import flag
from gui.kit.texts import T
from gui.kit.widgets import popup, px, scrolled, toolbar
from gui.present import group_title, ping_text, server_lines

if TYPE_CHECKING:
    from gui.window import MainWindow

_GROUP = "g:"  # префикс iid строки подписки; iid строки сервера — автоматический


def _matches(servers: list[Server], query: str) -> list[Server]:
    q = query.lower()
    return [s for s in servers if q in s.name.lower()] if q else servers


class SubscriptionsView(ttk.Frame):
    """Дерево подписок с поиском. Подписки перестраиваются по событиям контроллера."""

    def __init__(self, master, win: "MainWindow") -> None:
        super().__init__(master)
        self._win = win
        self._ctrl = win.ctrl
        self._filter = ""
        self._search_job = None
        self._busy: set[str] = set()
        self._rows: dict[str, tuple[str, Server]] = {}   # iid → (sub_id, сервер)
        self._build()

    # --- построение ---

    def _build(self) -> None:
        head = ttk.Frame(self)
        head.pack(fill="x", pady=px(0, 8))
        ttk.Label(head, text=T.subs.title, font="TkCaptionFont").pack(side="left")
        add = ttk.Menubutton(head, text=T.subs.add)
        add["menu"] = menu = tk.Menu(add, tearoff=False)
        menu.add_command(label=T.subs.add_sub, command=self._on_add_subscription)
        menu.add_command(label=T.subs.add_links, command=self._on_add_links)
        toolbar(head, (T.subs.refresh, self._on_refresh_all), (T.subs.ping, self._on_ping_all)).pack(side="right")
        add.pack(side="right", padx=px(0, 6))
        self._search = ttk.Entry(self, placeholder=T.subs.search)
        self._search.pack(fill="x", pady=px(0, 8))
        self._search.bind("<KeyRelease>", self._on_search)

        box, self._tree = scrolled(self, ttk.Treeview, columns=("ports", "ping"), show="tree",
                                   style="List.Treeview")
        box.pack(fill="both", expand=True)
        t = self._tree
        t.column("#0", width=px(300))
        t.column("ports", width=px(90), stretch=False)
        t.column("ping", width=px(70), stretch=False)
        t.tag_configure("group", font="TkHeadingFont")
        t.bind("<Double-Button-1>", self._on_activate)
        t.bind("<Return>", self._on_activate)
        t.bind("<Button-3>", self._on_menu)
        t.bind("<<TreeviewOpen>>", self._on_open)
        t.bind("<<TreeviewClose>>", self._on_close)

    def rebuild(self) -> None:
        self._tree.delete(*self._tree.get_children())
        self._rows.clear()
        for sid in self._ctrl.store.groups():
            self._tree.insert("", "end", iid=_GROUP + sid, open=sid not in self._ctrl.store.collapsed, tags="group")
            self.rebuild_group(sid)

    def rebuild_group(self, sub_id: str) -> None:
        gid = _GROUP + sub_id
        if not self._tree.exists(gid):
            self.rebuild()
            return
        for iid in self._tree.get_children(gid):
            self._rows.pop(iid, None)
        self._tree.delete(*self._tree.get_children(gid))
        servers = self._ctrl.store.servers.get(sub_id, [])
        shown = _matches(servers, self._filter)
        for s in shown:
            cc, text = server_lines(s)
            iid = self._tree.insert(gid, "end", text=text, image=flag(cc), values=("", ""))
            self._rows[iid] = (sub_id, s)
        count = T.subs.count.format(shown=len(shown), total=len(servers)) if self._filter else len(shown)
        busy = T.subs.busy if sub_id in self._busy else ""
        self._tree.item(gid, text=f"{group_title(self._ctrl, sub_id)} ({count}){busy}")
        self.refresh_ports()
        for iid, (_, s) in self._rows.items():
            self._tree.set(iid, "ping", ping_text(self._ctrl.pings.get(s.id, False)))

    def refresh_ports(self) -> None:
        """Колонка «Порты»: включённые порты, на которых стоит сервер."""
        store = self._ctrl.store
        by_server: dict[str, list[str]] = {}
        for b in store.bindings:
            if b.enabled and (srv := store.resolve(b)):
                by_server.setdefault(srv.id, []).append(str(b.port))
        for iid, (_, s) in self._rows.items():
            self._tree.set(iid, "ports", ", ".join(by_server.get(s.id, [])))

    def update_ping(self, server_id: str) -> None:
        text = ping_text(self._ctrl.pings.get(server_id, False))
        for iid, (_, s) in self._rows.items():
            if s.id == server_id:
                self._tree.set(iid, "ping", text)

    def set_busy(self, sub_id: str, busy: bool) -> None:
        (self._busy.add if busy else self._busy.discard)(sub_id)
        self.rebuild_group(sub_id)

    def _target(self, sub_id: str) -> Binding | None:
        """Порт, на который уходит сервер подписки: выбранный в таблице портов, иначе первый порт подписки."""
        b = self._win.ports.selected()
        if b and b.sub_id == sub_id:
            return b
        own = self._ctrl.store.bindings_of(sub_id)
        return own[0] if own else None

    # --- обработчики ---

    def _on_open(self, _e=None) -> None:
        self._on_collapse(False)

    def _on_close(self, _e=None) -> None:
        self._on_collapse(True)

    def _on_collapse(self, on: bool) -> None:
        iid = self._tree.focus()
        if iid.startswith(_GROUP):
            self._ctrl.set_collapsed(iid.removeprefix(_GROUP), on)

    def _on_activate(self, _e=None) -> None:
        """Сервер → порт подписки (_target); портов нет — новый порт."""
        if row := self._rows.get(self._tree.focus()):
            self._on_connect(*row)

    def _on_connect(self, sub_id: str, server: Server) -> None:
        if b := self._target(sub_id):
            self._ctrl.assign(b.id, server)
        else:
            self._on_add_port(sub_id, server)

    def _on_add_port(self, sub_id: str, server: Server | None = None) -> None:
        self._ctrl.add_binding(sub_id, server)

    def _on_menu(self, e) -> None:
        iid = self._tree.identify_row(e.y)
        if not iid:
            return
        self._tree.selection_set(iid)
        self._tree.focus(iid)
        if row := self._rows.get(iid):
            self._on_server_menu(*row)
        else:
            self._on_group_menu(iid.removeprefix(_GROUP))

    def _on_server_menu(self, sub_id: str, server: Server) -> None:
        manual = sub_id == MANUAL
        popup(self, [
            *[(T.subs.connect.format(port=b.port), lambda b=b: self._on_assign(b.id, server))
              for b in self._ctrl.store.bindings_of(sub_id)],
            (T.subs.open_new, lambda: self._on_add_port(sub_id, server)),
            "-",
            (T.subs.check_ping, lambda: self._on_ping([server])),
            not server.is_json and (T.subs.copy_link, lambda: self._win.on_copy(server.raw)),
            manual and (T.subs.delete_server, lambda: self._on_delete_server(server)),
        ])

    def _on_group_menu(self, sub_id: str) -> None:
        servers = _matches(self._ctrl.store.servers.get(sub_id, []), self._filter)
        common = [(T.subs.add_port, lambda: self._on_add_port(sub_id)),
                  (T.subs.ping_group, lambda: self._on_ping(servers)), "-"]
        if sub_id == MANUAL:
            popup(self, [*common, (T.subs.add_links, self._on_add_links)])
            return
        sub = self._ctrl.store.subscription(sub_id)
        popup(self, [
            *common,
            (T.subs.menu_refresh, lambda: self._on_refresh(sub_id)),
            (T.subs.menu_edit, lambda: self._on_edit(sub)),
            (T.subs.menu_copy_url, lambda: self._win.on_copy(sub.url)),
            "-",
            (T.subs.menu_delete, lambda: self._on_delete(sub)),
        ])

    def _on_assign(self, binding_id: str, server: Server) -> None:
        self._ctrl.assign(binding_id, server)

    def _on_ping(self, servers: list[Server]) -> None:
        self._ctrl.ping(servers)

    def _on_refresh(self, sub_id: str) -> None:
        self._ctrl.refresh(sub_id)

    def _on_delete_server(self, server: Server) -> None:
        self._ctrl.remove_manual_server(server.id)

    def _on_search(self, _e=None) -> None:
        if self._search_job:
            self.after_cancel(self._search_job)
        self._search_job = self.after(250, self._on_search_pause)

    def _on_search_pause(self) -> None:
        self._filter = self._search.get().strip()
        for sid in self._ctrl.store.groups():
            self.rebuild_group(sid)

    def _on_add_subscription(self) -> None:
        SubscriptionDialog(self._win, self._on_save_new)

    def _on_save_new(self, sub: Subscription) -> None:
        self._ctrl.add_subscription(sub)

    def _on_edit(self, sub: Subscription) -> None:
        SubscriptionDialog(self._win, self._on_save_edited, sub)

    def _on_save_edited(self, sub: Subscription) -> None:
        self._ctrl.update_subscription(sub)

    def _on_delete(self, sub: Subscription) -> None:
        if messagebox.askyesno(T.subs.delete_title, T.subs.delete_ask.format(name=sub.name), parent=self._win):
            self._ctrl.remove_subscription(sub.id)

    def _on_add_links(self) -> None:
        try:
            clip = self._win.clipboard_get()
        except tk.TclError:
            clip = ""
        initial = clip if "://" in clip or clip.strip().startswith(("{", "[")) else ""
        LinksDialog(self._win, self._on_links, initial)

    def _on_links(self, text: str) -> int:
        return self._ctrl.add_manual(text)

    def _on_refresh_all(self) -> None:
        self._ctrl.refresh_all()

    def _on_ping_all(self) -> None:
        self._on_ping([s for lst in self._ctrl.store.servers.values() for s in _matches(lst, self._filter)])
