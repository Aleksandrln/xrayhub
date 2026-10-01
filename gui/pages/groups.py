"""Колонка «Группы»: плашка «включить/выключить все», фильтр, карточки групп (порт, рабочий сервер, участники)."""
from __future__ import annotations

import time
import tkinter as tk
from tkinter import messagebox
from typing import TYPE_CHECKING

from app.models import Group, Member
from app.store import Store
from common.parser.models import Server
from gui.dialogs import GroupDialog
from gui.kit.cache import Cache, Keyed
from gui.kit.flags import flag
from gui.kit.icons import icon
from gui.kit.power import PowerButton
from gui.kit.texts import T
from gui.kit.theme import (ACCENT, BADGE, BG, CARD, GREEN, GREY, MUTED, PANEL, RED, ROW_ACTIVE, TEXT, YELLOW,
                           fmt_clock, fmt_speed, ping_text, plain, px, split_flag)
from gui.kit.widgets import (Line, ScrollFrame, bind_tree, button, choice, frame, header, label, popup, radio,
                             recolor, switch, tip)
from gui.present import group_status, source_title

if TYPE_CHECKING:
    from gui.window import MainWindow

_WIDTH = 440  # ширина колонки; список серверов получает остаток окна


class _MemberRow(tk.Frame):
    """Участник раскрытой группы: «рабочий», вид (подписка целиком или сервер), выбранный в нём сервер, пинг.
    Рабочий участник — на фоне BG."""

    def __init__(self, master, card: "_GroupCard", index: int, m: Member) -> None:
        super().__init__(master, bg=master.cget("bg"))
        self.card, self.pos, self.member = card, index, m
        self.cache = Cache()
        self.build()

    def build(self) -> None:
        self.columnconfigure(2, weight=1)
        radio(self, self.card.working, str(self.pos), self.on_pick).grid(row=0, column=0, rowspan=2, padx=px(2, 4))
        kind = icon("server" if self.member.server_id else "subs", 14, MUTED)
        label(self, image=kind).grid(row=0, column=1, rowspan=2, padx=px(0, 8))
        self.title = Line(self, "", 10)
        self.title.grid(row=0, column=2, sticky="ew", pady=px(3, 0))
        sub = frame(self)
        sub.grid(row=1, column=2, sticky="ew", pady=px(0, 3))
        self.flag = label(sub)
        self.flag.pack(side="left", padx=px(0, 5))
        self.detail = Line(sub, "", 9, MUTED)
        self.detail.pack(side="left", fill="x", expand=True)
        self.ping = label(self, "", 9, MUTED)
        self.ping.grid(row=0, column=3, rowspan=2, padx=px(6, 0))
        button(self, "", self.on_menu, "tool", "more", T.hint.member_menu).grid(row=0, column=4, rowspan=2)
        bind_tree(self, "<Button-3>", self.on_menu)

    def refresh(self, working: bool) -> None:
        ctrl, g, m = self.card.ctrl, self.card.group, self.member
        if (old := self.cget("bg")) != (bg := BG if working else self.card.cget("bg")):
            recolor(self, old, bg)
        srv = ctrl.store.pick(g, m)
        source = source_title(ctrl, m.sub_id)
        cc, name = split_flag(srv.name if srv else m.server_name)
        self.cache.set(self.flag, image=flag(cc))
        if m.server_id:
            self.title.show(name or m.server_name)
            self.detail.show(T.groups.member_from.format(name=source))
        else:
            self.title.show(T.groups.member_sub.format(name=source))
            self.detail.show(name if srv else T.groups.no_servers)
        txt, color = ping_text(ctrl.pings.ms.get(srv.id, False) if srv else False)
        self.cache.set(self.ping, text=txt, fg=color)

    # --- обработчики ---

    def on_pick(self) -> None:
        if srv := self.card.ctrl.store.pick(self.card.group, self.member):
            self.card.ctrl.choose(self.card.group.id, srv)

    def on_menu(self, _e=None) -> str:
        srv = self.card.ctrl.store.pick(self.card.group, self.member)
        popup(self, [
            srv and (T.section.check_ping, self.on_ping),
            (T.groups.menu_remove, self.on_remove),
        ])
        return "break"

    def on_ping(self) -> None:
        if srv := self.card.ctrl.store.pick(self.card.group, self.member):
            self.card.ctrl.ping([srv])

    def on_remove(self) -> None:
        self.card.ctrl.remove_member(self.card.group.id, self.member)


def _layout(store: Store, g: Group) -> tuple:
    """Всё, от чего зависит раскладка карточки: при изменении карточка строится заново."""
    return (g.id, bool(g.port), tuple((m.sub_id, m.server_id) for m in g.members), _expanded(store, g))


def _expanded(store: Store, g: Group) -> bool:
    return len(g.members) > 1 and g.id in store.view.expanded


class _GroupCard(tk.Frame):
    """Группа в две строки: точка, имя, «N VPN», порт, копирование, переключатель, меню; ниже рабочий сервер
    (клик — выбор из серверов группы), пинг и состояние. Раскрытая — ещё строки участников."""

    def __init__(self, master, panel: "GroupsPanel", g: Group) -> None:
        super().__init__(master, bg=CARD, highlightthickness=px(1))
        self.panel, self.group = panel, g
        self.ctrl = panel._win.ctrl
        self.cache = Cache()
        self.enabled = tk.BooleanVar(value=g.enabled)
        self.working = tk.StringVar()  # индекс рабочего участника для radio
        self.vpns: tk.Label | None = None
        self.members: list[_MemberRow] = []
        self.build()

    def build(self) -> None:
        g, store = self.group, self.ctrl.store
        head = frame(self)
        head.pack(fill="x", padx=px(10, 2), pady=px(4, 0))
        self.dot = label(head, "●", 9, GREY)
        self.dot.pack(side="left", padx=px(0, 6))
        button(head, "", self.on_menu, "tool", "more", T.hint.group_menu).pack(side="right")
        switch(head, self.enabled, self.on_switch).pack(side="right", padx=px(2, 0))
        if g.port:
            button(head, "", self.on_copy, "tool", "copy", T.hint.copy).pack(side="right")
        self.port = label(head, "", 9, MUTED)
        self.port.pack(side="right", padx=px(6, 2))
        if len(g.members) > 1:
            self.vpns = label(head, "", 9, MUTED, bg=BADGE, padx=px(6), pady=px(1), cursor="hand2")
            self.vpns.pack(side="right", padx=px(6, 0))
            self.vpns.bind("<Button-1>", self.on_expand)  # до bind_tree: "break" не пускает клик в карточку
            tip(self.vpns, T.hint.expand)
        self.name = Line(head, "", 10, bold=True)
        self.name.pack(side="left", fill="x", expand=True)

        line = frame(self)
        line.pack(fill="x", padx=px(25, 10), pady=px(0, 6))
        line.columnconfigure(1, weight=3)
        line.columnconfigure(4, weight=2)
        self.flag = label(line, cursor="hand2")
        self.flag.grid(row=0, column=0, padx=px(0, 6))
        self.server = Line(line, "", 9)
        self.server.configure(cursor="hand2")
        self.server.grid(row=0, column=1, sticky="ew")
        self.chevron = label(line, "▾", 9, MUTED, cursor="hand2")
        self.chevron.grid(row=0, column=2, padx=px(4, 8))
        for w in (self.flag, self.server, self.chevron):
            w.bind("<Button-1>", self.on_servers)
        self.ping = label(line, "", 9, MUTED)
        self.ping.grid(row=0, column=3, padx=px(0, 8))
        self.status = Line(line, "", 9, MUTED)
        self.status.configure(anchor="e")
        self.status.grid(row=0, column=4, sticky="ew")

        for w in (head, line):
            bind_tree(w, "<Button-1>", self.on_click)
            bind_tree(w, "<Button-3>", self.on_menu)
        self.bind("<Button-1>", self.on_click)
        self.bind("<Button-3>", self.on_menu)

        if _expanded(store, g):
            box = frame(self)
            box.pack(fill="x", padx=px(25, 6), pady=px(0, 6))
            frame(box, BADGE, height=px(1)).pack(fill="x", pady=px(0, 4))
            for i, m in enumerate(g.members):
                row = _MemberRow(box, self, i, m)
                row.pack(fill="x", pady=px(1, 0))
                self.members.append(row)
            bar = frame(box)
            bar.pack(fill="x", pady=px(6, 0))
            button(bar, T.groups.add_sub, self.on_add_sub).pack(side="left")
            button(bar, T.groups.add_server, self.on_add_server).pack(side="left", padx=px(6, 0))
            button(bar, T.groups.ping_all, self.on_ping_all, "", "ping").pack(side="right")

    def set_group(self, g: Group) -> None:
        """Группа из store: раскладка та же (_layout), объекты могли смениться."""
        self.group = g
        for row, m in zip(self.members, g.members):
            row.member = m
        self.refresh()

    def refresh(self) -> None:
        ctrl, g, store = self.ctrl, self.group, self.ctrl.store
        selected = store.selected_group() is g
        if (old := self.cget("bg")) != (bg := ROW_ACTIVE if selected else CARD):
            recolor(self, old, bg)
        edge = ACCENT if selected else BADGE
        self.cache.set(self, highlightbackground=edge, highlightcolor=edge)
        text, color = group_status(ctrl, g)
        self.cache.set(self.dot, fg=color)
        self.name.show(g.name, TEXT if g.port else MUTED)
        if self.vpns:
            mark = "▴" if _expanded(store, g) else "▾"
            self.cache.set(self.vpns, text=f"{T.groups.vpn_count.format(n=len(g.members))} {mark}")
        self.cache.set(self.port, text=f"{store.settings.listen}:{g.port}" if g.port else T.groups.no_port)
        if self.enabled.get() != g.enabled:
            self.enabled.set(g.enabled)

        srv = store.resolve(g)
        if srv:
            cc, name = split_flag(srv.name)
            self.server.show(name or srv.name, TEXT)
        elif g.server_name:
            cc, name = split_flag(g.server_name)
            self.server.show(name + T.groups.missing, RED)
        else:
            cc = ""
            self.server.show(T.groups.no_servers, MUTED)
        self.cache.set(self.flag, image=flag(cc))
        txt, pcolor = ping_text(ctrl.pings.ms.get(srv.id, False) if srv else False)
        self.cache.set(self.ping, text=txt, fg=pcolor)
        if color == GREEN and (stats := ctrl.ports.stats.get(g.port)):
            text = T.groups.traffic.format(up=fmt_speed(stats["up"]), down=fmt_speed(stats["down"]))
        self.status.show(text, MUTED if color in (GREEN, GREY) else color)

        working = store.member_of(g, srv) if srv else None
        if self.members and self.working.get() != (w := str(g.members.index(working)) if working else ""):
            self.working.set(w)
        for row in self.members:
            row.refresh(row.member is working)

    # --- обработчики ---

    def on_click(self, _e=None) -> None:
        self.panel._win.subs.select(self.group.id)

    def on_menu(self, _e=None) -> str:
        self.panel._on_group_menu(self.group)
        return "break"

    def on_expand(self, _e=None) -> str:
        g = self.group
        self.ctrl.set_expanded(g.id, not _expanded(self.ctrl.store, g))
        self.panel.rebuild()
        return "break"

    def on_servers(self, _e=None) -> str:
        """Меню выбора рабочего сервера: участник-подписка — подменю её серверов."""
        store, g = self.ctrl.store, self.group
        items: list = []
        for m in g.members:
            if not m.server_id:
                servers = store.servers.get(m.sub_id, [])
                items.append((T.groups.member_sub.format(name=source_title(self.ctrl, m.sub_id)),
                              [(plain(s.name), lambda s=s: self.on_choose(s)) for s in servers]))
            elif srv := store.pick(g, m):
                items.append((plain(srv.name), lambda srv=srv: self.on_choose(srv)))
        if len(items) == 1 and isinstance(items[0][1], list):  # одна подписка — сразу её серверы
            items = items[0][1]
        popup(self, items)
        return "break"

    def on_choose(self, server: Server) -> None:
        self.ctrl.choose(self.group.id, server)

    def on_switch(self) -> None:
        self.ctrl.set_group_enabled(self.group.id, self.enabled.get())

    def on_copy(self) -> None:
        self.panel._win.on_copy(f"socks5://127.0.0.1:{self.group.port}")

    def on_add_sub(self) -> None:
        self.panel._on_add_sub_menu(self.group)

    def on_add_server(self) -> None:
        self.panel._on_add_server_menu(self.group)

    def on_ping_all(self) -> None:
        self.ctrl.ping_group(self.group)


class GroupsPanel(tk.Frame):
    def __init__(self, master, win: "MainWindow") -> None:
        super().__init__(master, bg=PANEL, width=px(_WIDTH))
        self._win = win
        self._props = Cache()
        self._since: dict[str, float] = {}  # id группы → time.monotonic() перехода в «работает»
        self._build()
        self.after(1000, self._on_tick)

    # --- построение ---

    def _build(self) -> None:
        self.pack_propagate(False)
        header(self, T.groups.title, (T.groups.add, self._on_add)).pack(fill="x", padx=px(16), pady=px(16, 12))

        plaque = frame(self, CARD)
        plaque.pack(fill="x", padx=px(16), pady=px(0, 10))
        self._power = PowerButton(plaque, 48, self._on_power, hint=T.hint.power_all)
        self._power.pack(side="left", padx=px(12), pady=px(10))
        traffic = frame(plaque)
        traffic.pack(side="right", padx=px(12))
        self._up, self._down = label(traffic, "", 9, MUTED), label(traffic, "", 9, MUTED)
        for w in (self._up, self._down):
            w.pack(anchor="e")
        texts = frame(plaque)
        texts.pack(side="left", fill="x", expand=True)
        self._state = Line(texts, "", 10, bold=True)
        self._state.pack(fill="x")
        self._timer = Line(texts, "", 10, ACCENT)
        self._timer.pack(fill="x")

        bar = frame(self)
        bar.pack(fill="x", padx=px(16), pady=px(0, 8))
        self._filter = tk.StringVar(value="on" if self._win.ctrl.store.view.enabled_groups else "all")
        choice(bar, [("all", T.groups.all), ("on", T.groups.enabled_only)], self._filter,
               self._on_filter).pack(side="right")
        self._count = Line(bar, "", 9, MUTED)
        self._count.pack(side="left", fill="x", expand=True)

        self._scroll = ScrollFrame(self)
        self._scroll.pack(fill="both", expand=True, padx=px(16, 0))
        self._empty = label(self._scroll.body, T.groups.empty, 10, MUTED, justify="left", wraplength=px(_WIDTH - 60))
        self._cards = Keyed(self._scroll.body, self._card_key, self._new_card, _GroupCard.set_group,
                            fill="x", pady=px(0, 6), padx=px(0, 10))

    def _card_key(self, g: Group) -> tuple:
        return _layout(self._win.ctrl.store, g)

    def _new_card(self, g: Group) -> _GroupCard:
        return _GroupCard(self._scroll.body, self, g)

    def rebuild(self) -> None:
        """Карточки по группам store: новая строится только у группы, у которой сменилась раскладка."""
        self._track()
        store = self._win.ctrl.store
        groups = [g for g in store.groups if g.enabled or not store.view.enabled_groups]
        self._cards.sync(groups)
        if store.groups:
            self._empty.pack_forget()
        else:
            self._empty.pack(anchor="w", pady=px(10), padx=px(6))
        self._show_power()

    def refresh(self) -> None:
        self._track()
        for card in self._cards.widgets.values():
            card.refresh()
        self._show_power()

    def _track(self) -> None:
        ctrl, now = self._win.ctrl, time.monotonic()
        running = {g.id for g in ctrl.store.groups if group_status(ctrl, g)[1] == GREEN}
        self._since = {gid: self._since.get(gid, now) for gid in running}

    def _show_power(self) -> None:
        """Плашка: состояние, время работы, сколько включённых групп работает, их суммарный трафик."""
        ctrl, groups = self._win.ctrl, self._win.ctrl.store.groups
        enabled = [g for g in groups if g.enabled]
        self._count.show(T.groups.count.format(n=len(groups), on=len(enabled)))
        running = T.groups.running.format(n=len(self._since), total=len(enabled))
        if self._since:
            color, caption = ACCENT, T.power.on
            clock = fmt_clock(time.monotonic() - min(self._since.values()))
        else:
            colors = {group_status(ctrl, g)[1] for g in enabled}
            color, caption = (GREY, T.power.off) if not colors else (RED, T.power.error) if colors == {RED} \
                else (YELLOW, T.power.wait)
            clock = fmt_clock(0)
        self._power.show(color, bool(self._since))
        self._state.show(caption)
        self._timer.show(f"{clock} · {running}", color if color != GREY else MUTED)
        stats = [s for g in groups if g.id in self._since and (s := ctrl.ports.stats.get(g.port))]
        up, down = sum(s["up"] for s in stats), sum(s["down"] for s in stats)
        self._props.set(self._up, text=T.groups.up.format(speed=fmt_speed(up)) if stats else "")
        self._props.set(self._down, text=T.groups.down.format(speed=fmt_speed(down)) if stats else "")

    def _on_group_menu(self, g: Group) -> None:
        """Меню группы: у карточки группы и у метки группы в строке сервера на странице «Серверы»."""
        socks, http = f"socks5://127.0.0.1:{g.port}", f"http://127.0.0.1:{g.port}"
        on = g.enabled
        popup(self, [
            (T.groups.menu_edit, lambda: self._on_edit(g)),
            (T.groups.menu_disable if on else T.groups.menu_enable, lambda: self._on_set_enabled(g, not on)),
            (T.groups.menu_add_sub, [(source_title(self._win.ctrl, sid), lambda sid=sid: self._on_add_sub(g, sid))
                                     for sid in self._free_subs(g)]),
            (T.groups.menu_add_server, [(source_title(self._win.ctrl, sid),
                                         [(plain(s.name), lambda s=s: self._on_add_server(g, s)) for s in servers])
                                        for sid, servers in self._free_servers(g)]),
            g.port and (T.groups.menu_copy.format(url=socks), lambda: self._win.on_copy(socks)),
            g.port and (T.groups.menu_copy.format(url=http), lambda: self._win.on_copy(http)),
            "-",
            (T.groups.menu_delete, lambda: self._on_delete(g)),
        ])

    def _free_subs(self, g: Group) -> list[str]:
        """Подписки, ещё не входящие в группу целиком."""
        whole = {m.sub_id for m in g.members if not m.server_id}
        return [sid for sid in self._win.ctrl.store.sources() if sid not in whole]

    def _free_servers(self, g: Group) -> list[tuple[str, list[Server]]]:
        """Серверы, которых нет в группе, по подпискам."""
        store = self._win.ctrl.store
        have = {s.id for s in store.servers_of(g)}
        return [(sid, servers) for sid in store.sources()
                if (servers := [s for s in store.servers.get(sid, []) if s.id not in have])]

    # --- обработчики ---

    def _on_tick(self) -> None:
        """Таймер плашки; состояния групп обновляют события контроллера."""
        self._track()
        self._show_power()
        self.after(1000, self._on_tick)

    def _on_power(self) -> None:
        ctrl = self._win.ctrl
        ctrl.set_all(not any(g.enabled for g in ctrl.store.groups))

    def _on_filter(self) -> None:
        self._win.ctrl.set_view(enabled_groups=self._filter.get() == "on")
        self.rebuild()

    def _on_add(self) -> None:
        self._win.ctrl.add_group(T.groups.default_name, [])

    def _on_add_sub_menu(self, g: Group) -> None:
        popup(self, [(source_title(self._win.ctrl, sid), lambda sid=sid: self._on_add_sub(g, sid))
                     for sid in self._free_subs(g)])

    def _on_add_server_menu(self, g: Group) -> None:
        popup(self, [(source_title(self._win.ctrl, sid), [(plain(s.name), lambda s=s: self._on_add_server(g, s))
                                                          for s in servers])
                     for sid, servers in self._free_servers(g)])

    def _on_add_sub(self, g: Group, sub_id: str) -> None:
        self._win.ctrl.add_sub_to_group(g.id, sub_id)

    def _on_add_server(self, g: Group, server: Server) -> None:
        self._win.ctrl.add_to_group(g.id, server)

    def _on_edit(self, g: Group) -> None:
        GroupDialog(self._win, self._win.ctrl, g, self._on_save_edited)

    def _on_save_edited(self, group_id: str, name: str, subs: list[str], port: int) -> str:
        return self._win.ctrl.update_group(group_id, name, subs, port)

    def _on_set_enabled(self, g: Group, on: bool) -> None:
        self._win.ctrl.set_group_enabled(g.id, on)

    def _on_delete(self, g: Group) -> None:
        if messagebox.askyesno(T.groups.delete_title, T.groups.delete_ask.format(name=g.name), parent=self._win):
            self._win.ctrl.remove_group(g.id)
