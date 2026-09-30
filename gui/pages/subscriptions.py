"""Экран «Подписки»: поиск, секция на каждую подписку, строки серверов, чипы групп в заголовке секции."""
from __future__ import annotations

import sys
import tkinter as tk
from tkinter import messagebox
from typing import TYPE_CHECKING

from app.models import Group, Subscription
from app.store import MANUAL
from common.parser.models import Server
from gui.dialogs import LinksDialog, SubscriptionDialog
from gui.kit.flags import flag
from gui.kit.icons import icon
from gui.kit.texts import T
from gui.kit.theme import (ACCENT, BADGE, BG, BORDER, CARD, MUTED, PANEL, ROW_ACTIVE, ROW_HOVER, ping_text, px,
                           split_flag)
from gui.kit.widgets import Line, ScrollFrame, bind_tree, button, entry, frame, header, label, popup, tip
from gui.present import group_status, source_title

if TYPE_CHECKING:
    from gui.window import MainWindow


def _matches(servers: list[Server], query: str) -> list[Server]:
    q = query.lower()
    return [s for s in servers if q in s.name.lower()] if q else servers


class _ServerRow(tk.Frame):
    def __init__(self, master, section: "_SubSection", server: Server) -> None:
        super().__init__(master, bg=CARD, cursor="hand2")
        self.section, self.server = section, server
        self.active = False
        self.hover = False
        self.build()

    def build(self) -> None:
        self.bar = frame(self, width=px(3))
        self.bar.pack(side="left", fill="y")
        cc, name = split_flag(self.server.name)
        self.flag = label(self, image=flag(cc))
        self.flag.pack(side="left", padx=px(10), pady=px(10))
        self.open = label(self, image=icon("open", 18, MUTED), cursor="hand2", padx=px(10), pady=px(8))
        self.open.pack(side="right", padx=px(0, 6))
        tip(self.open, T.section.open_new)
        self.open.bind("<Button-1>", self.on_open)  # раньше bind_tree: "break" не пускает клик в on_click
        self.ping = label(self, "", 10, MUTED, width=7, anchor="e")
        self.ping.pack(side="right")
        self.ports = label(self, "", 9, ACCENT, bold=True)
        self.ports.pack(side="right", padx=px(8, 0))
        mid = frame(self)
        mid.pack(side="left", fill="x", expand=True, pady=px(7))
        self.title_lbl = Line(mid, name or self.server.name)
        self.title_lbl.pack(fill="x")
        self.detail = Line(mid, self.server.label, 9, MUTED)
        self.detail.pack(fill="x")
        self.paintable = [self, self.flag, mid, self.title_lbl, self.detail, self.ping, self.ports, self.open]

        bind_tree(self, "<Button-1>", self.on_click)
        bind_tree(self, "<Button-3>", self.on_menu)
        bind_tree(self, "<Enter>", self.on_enter)
        bind_tree(self, "<Leave>", self.on_leave)

    def paint(self) -> None:
        bg = ROW_ACTIVE if self.active else ROW_HOVER if self.hover else CARD
        for w in self.paintable:
            w.configure(bg=bg)
        self.bar.configure(bg=ACCENT if self.active else bg)

    def set_state(self, active: bool, ports: list[int], ping) -> None:
        self.active = active
        self.ports.configure(text="  ".join(f"⇄{p}" for p in ports))
        self.show_ping(ping)
        self.paint()

    def show_ping(self, ping) -> None:
        txt, color = ping_text(ping)
        self.ping.configure(text=txt, fg=color)

    # --- обработчики ---

    def on_click(self, _e=None) -> None:
        self.section.on_connect(self.server)

    def on_open(self, _e=None) -> str:
        self.section.on_open(self.server)
        return "break"

    def on_menu(self, _e=None) -> None:
        self.section.on_server_menu(self.server)

    def on_enter(self, _e=None) -> None:
        self.hover = True
        self.paint()

    def on_leave(self, _e=None) -> None:
        self.hover = False
        self.paint()


class _GroupChip(tk.Frame):
    """Группа в заголовке секции. Выбранный чип — группа, в которой клик по серверу делает его рабочим."""

    def __init__(self, master, section: "_SubSection", g: Group) -> None:
        super().__init__(master, bg=BADGE, cursor="hand2", highlightthickness=px(2), width=px(130), height=px(28))
        self.section, self.group = section, g
        self.build()

    def build(self) -> None:
        self.pack_propagate(False)
        self.dot = label(self, "●", 10)
        self.dot.pack(side="left", padx=px(8, 2))
        self.caption = Line(self, "", 10, bold=True)
        self.caption.pack(side="left", fill="x", expand=True, padx=px(0, 6))
        bind_tree(self, "<Button-1>", self.on_click)
        bind_tree(self, "<Double-Button-1>", self.on_double_click)
        bind_tree(self, "<Button-3>", self.on_menu)

    def set_look(self, g: Group, selected: bool, color: str) -> None:
        self.group = g
        self.caption.show(g.name)
        edge = ACCENT if selected else PANEL
        self.configure(highlightbackground=edge, highlightcolor=edge)
        self.dot.configure(fg=color)

    # --- обработчики ---

    def on_click(self, _e=None) -> None:
        self.section.on_select_target(self.group.id)

    def on_double_click(self, _e=None) -> None:
        ctrl = self.section.ctrl
        ctrl.set_group_enabled(self.group.id, not any(b.enabled for b in ctrl.store.bindings_of(self.group.id)))

    def on_menu(self, _e=None) -> None:
        self.section.view._win.groups.on_group_menu(self.group)


class _SubSection(tk.Frame):
    """Подписка: серверы и чипы групп, в которые она входит. Выбранный чип — группа, в которой клик по серверу
    делает его рабочим."""

    def __init__(self, master, view: "SubscriptionsView", sub_id: str) -> None:
        super().__init__(master, bg=BG)
        self.view, self.ctrl, self.sub_id = view, view._win.ctrl, sub_id
        self.caption = source_title(self.ctrl, sub_id)
        self.rows: dict[str, _ServerRow] = {}
        self.chips: dict[str, _GroupChip] = {}
        self.target: str | None = None      # id группы, в которой клик по серверу выбирает его
        self.collapsed = sub_id in self.ctrl.store.collapsed
        self.build()

    # --- построение ---

    def build(self) -> None:
        head = frame(self, PANEL)
        head.pack(fill="x")
        self.arrow = label(head, "▸" if self.collapsed else "▾", 11, MUTED, cursor="hand2")
        self.arrow.pack(side="left", padx=px(10, 4), pady=px(8))
        self.title_lbl = label(head, self.caption, 11, bold=True, cursor="hand2")
        self.title_lbl.pack(side="left")
        self.count_lbl = label(head, "", 10, MUTED)
        self.count_lbl.pack(side="left", padx=px(8))
        for w in (self.arrow, self.title_lbl, self.count_lbl):
            w.bind("<Button-1>", self.on_toggle)

        button(head, "", self.on_menu, "tool", "more", T.hint.sub_menu).pack(side="right", padx=px(0, 6))
        if self.sub_id != MANUAL:
            button(head, "", self.on_refresh, "tool", "refresh", T.hint.sub_refresh).pack(side="right")
        button(head, "", self.on_ping_all, "tool", "ping", T.hint.sub_ping).pack(side="right")
        button(head, T.section.add_group, self.on_new_group, hint=T.hint.sub_group).pack(side="right", padx=px(6))
        self.chip_box = frame(head)
        self.chip_box.pack(side="right", padx=px(4))

        self.body = frame(self, CARD)
        self.body.pack(fill="x")
        self.empty = label(self.body, "", 10, MUTED, pady=px(10))

    def rebuild(self) -> None:
        for w in self.body.winfo_children():
            if w is not self.empty:
                w.destroy()
        self.rows.clear()
        self.empty.pack_forget()
        servers = self.ctrl.store.servers.get(self.sub_id, [])
        q = self.view._filter
        shown = _matches(servers, q)
        self.count_lbl.configure(text=T.section.count.format(shown=len(shown), total=len(servers)) if q
                                 else str(len(shown)))
        # Frame, из которого удалили все дочерние виджеты, сохраняет прежнюю высоту — прячем его целиком.
        if self.collapsed:
            self.body.pack_forget()
        else:
            self.body.pack(fill="x")
            for s in shown:
                row = _ServerRow(self.body, self, s)
                row.pack(fill="x")
                frame(self.body, BORDER, height=1).pack(fill="x")
                self.rows[s.id] = row
            if not shown:
                self.empty.configure(text=T.section.not_found if q else T.section.no_servers)
                self.empty.pack(fill="x")
        self.refresh_bindings()

    def set_busy(self, busy: bool) -> None:
        self.title_lbl.configure(text=self.caption + (T.section.busy if busy else ""))

    def refresh_bindings(self) -> None:
        groups = self.ctrl.store.groups_of(self.sub_id)
        ids = [g.id for g in groups]
        if self.target not in ids:
            self.target = ids[0] if ids else None
        if list(self.chips) != ids:
            for c in self.chips.values():
                c.destroy()
            self.chips = {g.id: _GroupChip(self.chip_box, self, g) for g in groups}
            for c in self.chips.values():
                c.pack(side="left", padx=px(2))
        for g in groups:
            self.chips[g.id].set_look(g, g.id == self.target, group_status(self.ctrl, g)[1])
        self.refresh_rows()

    def refresh_rows(self) -> None:
        store, pings = self.ctrl.store, self.ctrl.pings.ms
        by_server: dict[str, list[int]] = {}
        for b in sorted(store.bindings, key=lambda b: b.port):
            if b.enabled and (srv := self.ctrl.server_of(b)):
                by_server.setdefault(srv.id, []).append(b.port)
        target = store.group(self.target) if self.target else None
        chosen = store.resolve(target) if target else None
        for sid, row in self.rows.items():
            row.set_state(bool(chosen and chosen.id == sid), by_server.get(sid, []), pings.get(sid, False))

    def update_ping(self, server_id: str) -> None:
        if row := self.rows.get(server_id):
            row.show_ping(self.ctrl.pings.ms.get(server_id, False))

    # --- обработчики ---

    def on_toggle(self, _e=None) -> None:
        self.collapsed = not self.collapsed
        self.arrow.configure(text="▸" if self.collapsed else "▾")
        self.ctrl.set_collapsed(self.sub_id, self.collapsed)
        self.rebuild()

    def on_select_target(self, group_id: str) -> None:
        self.target = group_id
        self.refresh_bindings()
        self.view._win.groups.refresh()

    def on_connect(self, server: Server) -> None:
        """Сервер → рабочий в выбранной группе; групп нет — новая группа из подписки."""
        if self.target:
            self.ctrl.choose(self.target, server)
        else:
            self.on_open(server)

    def on_open(self, server: Server | None = None) -> None:
        self.target = self.ctrl.group_from(self.sub_id, server).id

    def on_new_group(self) -> None:
        self.on_open()

    def on_add_to(self, g: Group, server: Server) -> None:
        self.ctrl.add_to_group(g.id, server)

    def on_remove_from(self, g: Group, server: Server) -> None:
        self.ctrl.remove_from_group(g.id, server)

    def on_refresh(self) -> None:
        self.ctrl.refresh(self.sub_id)

    def on_ping_all(self) -> None:
        self.ctrl.ping(_matches(self.ctrl.store.servers.get(self.sub_id, []), self.view._filter))

    def on_ping(self, server: Server) -> None:
        self.ctrl.ping([server])

    def on_delete_server(self, server: Server) -> None:
        self.ctrl.remove_manual_server(server.id)

    def on_server_menu(self, server: Server) -> None:
        store = self.ctrl.store
        target = store.group(self.target) if self.target else None
        others = [g for g in store.groups if all(s.id != server.id for s in store.servers_of(g))]
        single = target and store.member(target, server)   # сервер в группе отдельно, а не всей подпиской
        manual = self.sub_id == MANUAL
        popup(self, [
            target and (T.section.connect.format(group=target.name), lambda: self.on_connect(server)),
            (T.section.open_new, lambda: self.on_open(server)),
            others and (T.section.add_to, [(g.name, lambda g=g: self.on_add_to(g, server)) for g in others]),
            single and (T.section.remove_from.format(group=target.name), lambda: self.on_remove_from(target, server)),
            (T.section.check_ping, lambda: self.on_ping(server)),
            not server.is_json and (T.section.copy_link, lambda: self.view._win.on_copy(server.raw)),
            manual and "-",
            manual and (T.section.delete, lambda: self.on_delete_server(server)),
        ])

    def on_menu(self) -> None:
        view = self.view
        if self.sub_id == MANUAL:
            popup(self, [(T.section.menu_add_links, view._on_add_links)])
            return
        sub = self.ctrl.store.subscription(self.sub_id)
        popup(self, [
            (T.section.menu_refresh, self.on_refresh),
            (T.section.menu_edit, lambda: view._on_edit(sub)),
            (T.section.menu_copy_url, lambda: view._win.on_copy(sub.url)),
            "-",
            (T.section.menu_delete, lambda: view._on_delete(sub)),
        ])


class SubscriptionsView(tk.Frame):
    """Список подписок с поиском. Секции перестраиваются по событиям контроллера."""

    def __init__(self, master, win: "MainWindow") -> None:
        super().__init__(master, bg=BG)
        self._win = win
        self._filter = ""
        self._search_job = None
        self._sections: dict[str, _SubSection] = {}
        self._build()

    # --- построение ---

    def _build(self) -> None:
        header(self, T.subs.title, (T.subs.add_sub, self._on_add_subscription, "accent"),
               (T.subs.add_links, self._on_add_links), (T.subs.refresh, self._on_refresh_all, "", "refresh"),
               (T.subs.ping, self._on_ping_all, "", "ping")).pack(fill="x", padx=px(18), pady=px(16, 10))
        self._search = entry(self, placeholder=T.subs.search)
        self._search.pack(fill="x", padx=px(18), pady=px(0, 10))
        self._search.bind("<KeyRelease>", self._on_search)
        self._search.bind("<Escape>", self._on_search_clear)
        self._box = ScrollFrame(self)
        self._box.pack(fill="both", expand=True, padx=px(12, 0), pady=px(0, 8))
        self._empty = label(self._box.body, T.subs.empty, color=MUTED, justify="left")

    def rebuild(self) -> None:
        sources = self._win.ctrl.store.sources()
        for sid in list(self._sections):
            self._sections.pop(sid).destroy()
        self._empty.pack_forget()
        for sid in sources:
            sec = _SubSection(self._box.body, self, sid)
            sec.pack(fill="x", pady=px(0, 12), padx=px(0, 10))
            self._sections[sid] = sec
            try:
                sec.rebuild()
            except Exception:  # noqa: BLE001 — сбой одной подписки не скрывает остальные
                self._win.report_callback_exception(*sys.exc_info())
        if not sources:
            self._empty.pack(anchor="w", pady=px(20), padx=px(6))

    def rebuild_section(self, sub_id: str) -> None:
        if sec := self._sections.get(sub_id):
            sec.rebuild()
        else:
            self.rebuild()

    def refresh_bindings(self) -> None:
        for sec in self._sections.values():
            sec.refresh_bindings()

    def targets(self) -> set[str]:
        """Выбранные группы секций, где групп несколько: в них уходит клик по серверу."""
        return {sec.target for sec in self._sections.values() if len(sec.chips) > 1}

    def select_target(self, group_id: str) -> None:
        for sec in self._sections.values():
            if group_id in sec.chips:
                sec.on_select_target(group_id)

    def update_ping(self, server_id: str) -> None:
        for sec in self._sections.values():
            sec.update_ping(server_id)

    def set_busy(self, sub_id: str, busy: bool) -> None:
        if sec := self._sections.get(sub_id):
            sec.set_busy(busy)

    # --- обработчики ---

    def _on_search(self, _e=None) -> None:
        if self._search_job:
            self.after_cancel(self._search_job)
        self._search_job = self.after(250, self._on_search_pause)

    def _on_search_clear(self, _e=None) -> None:
        self._search.delete(0, "end")
        self._on_search()

    def _on_search_pause(self) -> None:
        self._filter = self._search.get().strip()
        for sec in self._sections.values():
            sec.rebuild()

    def _on_add_subscription(self) -> None:
        SubscriptionDialog(self._win, self._on_save_new)

    def _on_save_new(self, sub: Subscription) -> None:
        self._win.ctrl.add_subscription(sub)

    def _on_edit(self, sub: Subscription) -> None:
        SubscriptionDialog(self._win, self._on_save_edited, sub)

    def _on_save_edited(self, sub: Subscription) -> None:
        self._win.ctrl.update_subscription(sub)

    def _on_delete(self, sub: Subscription) -> None:
        if messagebox.askyesno(T.subs.delete_title, T.subs.delete_ask.format(name=sub.name), parent=self._win):
            self._win.ctrl.remove_subscription(sub.id)

    def _on_add_links(self) -> None:
        try:
            clip = self._win.clipboard_get()
        except tk.TclError:
            clip = ""
        initial = clip if "://" in clip or clip.strip().startswith(("{", "[")) else ""
        LinksDialog(self._win, self._on_links, initial)

    def _on_links(self, text: str) -> int:
        return self._win.ctrl.add_manual(text)

    def _on_refresh_all(self) -> None:
        self._win.ctrl.refresh_all()

    def _on_ping_all(self) -> None:
        self._win.ctrl.ping([s for lst in self._win.ctrl.store.servers.values() for s in _matches(lst, self._filter)])
