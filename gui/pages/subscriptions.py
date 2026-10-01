"""Экран «Серверы»: поиск, группировка и сортировка, разделы со строками серверов по колонкам и кнопками
добавления в группы."""
from __future__ import annotations

import re
import sys
import time
import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass, replace
from math import ceil
from tkinter import messagebox
from typing import TYPE_CHECKING

from app.models import Group, Member, Subscription
from app.store import MANUAL
from common.parser.models import Server
from gui.dialogs import LinksDialog, SubscriptionDialog
from gui.kit.cache import Cache, Keyed
from gui.kit.flags import flag
from gui.kit.icons import icon, svg_image
from gui.kit.texts import T
from gui.kit.theme import (ACCENT, BADGE, BG, BORDER, CARD, GREY, MUTED, PANEL, ROW_ACTIVE, ROW_HOVER, TEXT,
                           ping_text, px, split_flag)
from gui.kit.widgets import (Hint, Line, ScrollFrame, button, choice, entry, fit, frame, header, label, owner,
                             popup, recolor, tag_tree, toggle)
from gui.present import group_status, source_title

if TYPE_CHECKING:
    from gui.window import MainWindow

_ROW = "ServerRow"  # тег привязок строк сервера (tag_tree), обработчики — SubscriptionsView._on_row
_BTN = "RowButton"  # тег привязок кнопок строки, обработчики — SubscriptionsView._on_button*
_ROW_H = 36         # высота строки сервера, px макета
_FIRST = 20         # строк раздела до первой прокрутки
_CHUNK = 30         # строк, создаваемых за один проход очереди Tk при прокрутке
_TARGET_W = 72      # имя выбранной группы на кнопке добавления, px макета

# Колонки строки и заголовка над списком: (ширина px, вес): полоса, флаг, сервер (имя, протокол / транспорт /
# защита), подписка, кнопки добавления, пинг, кнопки строки. Растёт «Сервер»: у ячеек Line запрошенная ширина 1 px,
# поэтому у заголовка и строк одной ширины колонки совпадают. Ширина включает отступ ячейки (_put).
_COLUMNS = ((3, 0), (40, 0), (0, 1), (160, 0), (244, 0), (64, 0), (80, 0))
_SUB = 3  # «Подписка»: в группировке по подписке скрыта

_GROUPINGS = (("sub", T.view.by_sub), ("group", T.view.by_group), ("country", T.view.by_country),
              ("proto", T.view.by_proto), ("none", T.view.by_none))
_WORD = re.compile(r"[^\W\d_]+")

# Сервер в выбранной группе (SubscriptionsView._inside): отдельным участником (кнопка убирает) или через подписку
_OWN, _VIA_SUB = "own", "sub"


@dataclass
class _Plan:
    """Раздел списка. key — ключ Keyed и Store.collapsed: id подписки или «группировка:ключ»."""
    key: str
    title: str
    servers: list[Server]
    sub_id: str = ""   # раздел подписки: её кнопки в заголовке
    cc: str = ""       # раздел страны: флаг в заголовке
    head: bool = True  # без группировки заголовка нет


def _by_id(item: Server) -> str:
    return item.id


def _plan_key(plan: _Plan) -> str:
    return plan.key


def _parts(s: Server) -> tuple[str, str, str]:
    """Протокол, транспорт, защита из Server.label; у xray-JSON с балансировщиком протокол — BALANCER."""
    parts = s.label.split(" / ")
    proto = "BALANCER" if "BALANCER" in parts else parts[0]
    return proto, *(parts[1:3] + ["—", "—"])[:2]


def _name_key(s: Server) -> str:
    return split_flag(s.name)[1].casefold()


def _ping_key(ms: int | None) -> tuple[int, int]:
    """Ответившие — по возрастанию, остальные (не проверен, идёт проверка, недоступен) — в конце."""
    return (0, ms) if isinstance(ms, int) and ms >= 0 else (1, 0)


def _country(cc: str, servers: list[Server]) -> str:
    """Название раздела страны: первое слово, общее у имён всех её серверов («Германия-1», «Германия-2»),
    иначе код страны."""
    if not cc:
        return T.view.no_country
    words = {m.group(0) if (m := _WORD.search(split_flag(s.name)[1])) else "" for s in servers}
    return words.pop() if len(words) == 1 and "" not in words else cc


def _ago(sec: float) -> str:
    if sec < 60:
        return T.ago.now
    if sec < 3600:
        return T.ago.minutes.format(n=int(sec // 60))
    if sec < 86400:
        return T.ago.hours.format(n=int(sec // 3600))
    return T.ago.days.format(n=int(sec // 86400))


def _columns(master: tk.Misc, show_sub: bool) -> None:
    for i, (width, weight) in enumerate(_COLUMNS):
        on = show_sub or i != _SUB
        master.columnconfigure(i, minsize=px(width) if on else 0, weight=weight if on else 0)


def _put(cells: list[tk.Widget], show_sub: bool) -> None:
    """Ячейки по колонкам _COLUMNS. Скрытая «Подписка» — grid_remove: grid() вернёт её на место."""
    last = len(cells) - 1
    for i, w in enumerate(cells):
        w.grid(row=0, column=i, sticky="nsew" if i == 0 else "ew",
               padx=(0, px(9 if i == 0 else 4 if i == last else 10)))
        if i == _SUB and not show_sub:
            w.grid_remove()


def _labeled(master, text: str, width: int) -> tk.Label:
    """Кнопка строки «значок + подпись» шириной width px макета. Пробел — зазор между значком и подписью."""
    return label(master, " " + text, 9, compound="left", anchor="w", width=px(width), height=px(22),
                 padx=px(7), pady=0)


class _ServerRow(tk.Frame):
    """Строка живёт, пока сервер есть в разделе: поиск и сворачивание её прячут, а не удаляют.
    Кнопки — метки с тегом _BTN: один bind_class на все строки."""

    def __init__(self, master, section: "_Section", server: Server) -> None:
        super().__init__(master, bg=CARD, cursor="hand2", height=px(_ROW_H))
        self.section, self.server = section, server
        self.active = False
        self.hover = False
        self.hot: tk.Widget | None = None  # кнопка под курсором
        self.look: tuple = ()              # кнопка добавления по последнему set_state: (группа, участие)
        self.cache = Cache()
        self.build()

    def build(self) -> None:
        show_sub = self.section.view._show_sub()
        self.grid_propagate(False)
        self.rowconfigure(0, weight=1)
        _columns(self, show_sub)
        self.bar = frame(self, width=px(3))
        self.flag = label(self)
        names = frame(self)
        self.title_lbl = Line(names)
        self.title_lbl.pack(fill="x")
        self.kind = Line(names, "", 9, GREY)
        self.kind.pack(fill="x")
        self.source = Line(self, "", 9, MUTED)

        # кнопка → (обработчик, подсказка); значки кнопок без подписи — в icons, их цвет меняет наведение
        self.actions: dict[tk.Widget, tuple[Callable[[_ServerRow], object], str]] = {}
        self.icons: dict[tk.Widget, tuple[str, int]] = {}
        adds = frame(self)
        self.use = _labeled(adds, T.section.use, 92)
        self.use.configure(image=icon("play", 12, ACCENT), highlightthickness=px(1), highlightbackground=BORDER)
        self.use.pack(side="left")
        self.actions[self.use] = (_ServerRow.on_use, T.hint.use)
        split = frame(adds, highlightthickness=px(1), highlightbackground=BORDER)
        split.pack(side="left", padx=px(6, 0))
        self.add = _labeled(split, "", 96)
        self.add.pack(side="left")
        self.actions[self.add] = (_ServerRow.on_add, "")  # подсказка — в show_add
        frame(split, BORDER, width=px(1)).pack(side="left", fill="y")
        self.pick = label(split, padx=px(4))
        self.pick.pack(side="left", fill="y")
        self.actions[self.pick] = (_ServerRow.on_groups, T.hint.add_menu)
        self.icons[self.pick] = ("caret", 12)

        self.ping = Line(self, "", 10, MUTED)
        self.ping.configure(anchor="e")
        buttons = frame(self)
        for name, method, hint in (("ping", _ServerRow.on_ping, T.section.check_ping),
                                   ("copy", _ServerRow.on_copy, T.section.copy_link),
                                   ("more", _ServerRow.on_menu, T.hint.sub_menu)):
            b = label(buttons, padx=px(5), pady=px(5))
            b.pack(side="left")
            if name == "copy" and self.server.is_json:  # у xray-JSON ссылки нет — на месте копирования пусто
                b.configure(image=svg_image("", 24, 14))
            else:
                self.actions[b] = (method, hint)
                self.icons[b] = (name, 14)
        _put([self.bar, self.flag, names, self.source, adds, self.ping, buttons], show_sub)
        self.paintable = [self, self.flag, names, self.title_lbl, self.kind, self.source, adds, self.use, split,
                          self.add, self.pick, self.ping, buttons, *buttons.winfo_children()]
        tag_tree(self, _ROW)
        for b in self.actions:
            tag_tree(b, _BTN)

    def set_server(self, server: Server) -> None:
        self.server = server
        cc, name = split_flag(server.name)
        self.cache.set(self.flag, image=flag(cc))
        self.title_lbl.show(name or server.name)
        self.kind.show(" / ".join(p for p in _parts(server) if p != "—"))
        self.source.show(source_title(self.section.ctrl, server.source))

    def paint(self) -> None:
        bg = ROW_ACTIVE if self.active else ROW_HOVER if self.hover else CARD
        for w in self.paintable:
            self.cache.set(w, bg=BADGE if w is self.hot else bg)
        for b, (name, size) in self.icons.items():
            self.cache.set(b, image=icon(name, size, TEXT if b is self.hot else MUTED))
        self.cache.set(self.bar, bg=ACCENT if self.active else bg)

    def set_state(self, active: bool, ping, target: str, inside: str) -> None:
        """target — имя выбранной группы ("" — групп нет), inside — сервер в ней: "", _OWN, _VIA_SUB."""
        self.active = active
        if (look := (target, inside)) != self.look:
            self.look = look
            self.show_add(target, inside)
        self.show_ping(ping)
        self.paint()

    def show_add(self, target: str, inside: str) -> None:
        """Кнопка добавления в выбранную группу: ✓ — сервер уже в ней; групп нет — новая группа."""
        text = fit(self.add, target or T.section.new_group, px(_TARGET_W))
        self.cache.set(self.add, text=" " + text, image=icon("check" if inside else "plus", 12,
                                                             ACCENT if inside else TEXT))
        hint = (T.hint.in_group if inside == _OWN else T.hint.in_group_sub if inside else T.hint.add_to) \
            if target else T.hint.new_group
        self.actions[self.add] = (_ServerRow.on_add, hint.format(group=target))

    def show_ping(self, ping) -> None:
        txt, color = ping_text(ping)
        self.ping.show(txt, color)

    # --- обработчики ---

    def on_click(self, _e=None) -> None:
        self.section.ctrl.connect(self.server)

    def on_use(self, _e=None) -> None:
        self.section.ctrl.connect(self.server)

    def on_add(self, _e=None) -> None:
        self.section.view._on_add(self.server)

    def on_groups(self, _e=None) -> None:
        """Меню захватывает ввод: уход курсора из строки до него не дойдёт."""
        self.hover, self.hot = False, None
        self.paint()
        self.section.view._on_add_menu(self.server, self.pick)

    def on_menu(self, _e=None) -> None:
        self.section.view._on_server_menu(self.server)

    def on_ping(self, _e=None) -> None:
        self.section.ctrl.ping([self.server])

    def on_copy(self, _e=None) -> None:
        self.section.view._win.on_copy(self.server.raw)

    def on_enter(self, _e=None) -> None:
        self.hover = True
        self.paint()

    def on_leave(self, e) -> None:
        """Переход курсора на виджет внутри строки — не уход из неё."""
        try:
            inside = owner(self.winfo_containing(e.x_root, e.y_root), _ServerRow) is self
        except KeyError:  # окно, созданное не через tkinter
            inside = False
        if not inside:
            self.hover = False
            self.paint()


class _AddMenu(tk.Toplevel):
    """Меню кнопки ▾ строки: группы (клик — добавить сервер, ▶ — добавить и подключить; ✓ — уже в группе)
    и «Новая группа». Закрывается выбором, Esc и кликом вне меню (захват ввода — grab)."""

    def __init__(self, view: "SubscriptionsView", server: Server, anchor: tk.Widget) -> None:
        super().__init__(view, bg=BORDER)
        self.view, self.server = view, server
        self.actions: dict[tk.Widget, Callable[[], object]] = {}  # пункт или его кнопка → действие
        self.hints: dict[tk.Widget, str] = {}
        self.hot: tk.Widget | None = None  # пункт или кнопка под курсором
        self.overrideredirect(True)
        self.build()
        self.place_under(anchor)
        self.bind("<ButtonPress>", self.on_press)
        self.bind("<Motion>", self.on_motion)
        self.bind("<Escape>", self.on_close)
        self.grab_set()
        self.focus_set()

    def build(self) -> None:
        store, srv = self.view._win.ctrl.store, self.server
        body = self.body = frame(self, BADGE)
        body.pack(fill="both", expand=True, padx=px(1), pady=px(1))
        Line(body, T.section.add_title.format(name=split_flag(srv.name)[1] or srv.name), 9, GREY).pack(
            fill="x", padx=px(10), pady=px(6, 4))
        selected = store.selected_group()
        for g in store.groups:
            item = frame(body, height=px(32))
            item.pack(fill="x")
            item.pack_propagate(False)
            label(item, "●", 8, group_status(self.view._win.ctrl, g)[1]).pack(side="left", padx=px(10, 6))
            play = label(item, image=icon("play", 14, ACCENT), padx=px(5), pady=px(5))
            play.pack(side="right", padx=px(0, 4))
            label(item, f":{g.port}" if g.port else T.status.no_port, 9, GREY).pack(side="right", padx=px(6))
            if any(s.id == srv.id for s in store.servers_of(g)):
                label(item, image=icon("check", 14, ACCENT)).pack(side="right")
            Line(item, g.name).pack(side="left", fill="x", expand=True)
            if g is selected:
                label(item, T.section.selected, 9, GREY).pack(side="left", padx=px(6, 0))
            self.actions[item] = lambda g=g: self.view._on_add_to(g, srv)
            self.actions[play] = lambda g=g: self.view._on_add_use(g, srv)
            self.hints[play] = T.hint.add_use
        frame(body, BORDER, height=px(1)).pack(fill="x", pady=px(4))
        item = frame(body, height=px(32))
        item.pack(fill="x", pady=px(0, 4))
        item.pack_propagate(False)
        label(item, image=icon("plus", 12, ACCENT)).pack(side="left", padx=px(8, 6))
        label(item, T.section.new_group).pack(side="left")
        self.actions[item] = lambda: self.view._on_new_group(srv)
        self.hints[item] = T.hint.new_group

    def place_under(self, anchor: tk.Widget) -> None:
        """Под anchor, правым краем к его правому краю; не влезает вниз — над ним."""
        self.update_idletasks()
        w, h = px(280), self.winfo_reqheight()
        x = max(0, anchor.winfo_rootx() + anchor.winfo_width() - w)
        y = anchor.winfo_rooty() + anchor.winfo_height() + px(2)
        if y + h > self.winfo_screenheight():
            y = anchor.winfo_rooty() - h - px(2)
        self.geometry(f"{w}x{h}+{x}+{y}")

    def _target(self, e) -> tk.Widget | None:
        """Пункт или кнопка под курсором; self — меню вне пунктов, None — вне меню."""
        try:
            w = self.winfo_containing(e.x_root, e.y_root)
        except KeyError:  # окно, созданное не через tkinter
            return None
        while w is not None and w is not self and w not in self.actions:
            w = w.master
        return w

    # --- обработчики ---

    def on_press(self, e) -> str:
        w = self._target(e)
        if w is not self:
            self.on_close()
        if action := self.actions.get(w):
            action()
        return "break"

    def on_motion(self, e) -> None:
        """Подсветка пункта (у кнопки ▶ — своя) и подсказка кнопки."""
        w = self._target(e)
        if w is self.hot:
            return
        if self.hot in self.actions:
            recolor(self.hot, BORDER, BADGE)
        if w in self.actions:
            recolor(w, BADGE, BORDER)
        self.hot = w
        hint = self.view._hint
        if w in self.hints:
            hint.show(w, self.hints[w])
        else:
            hint.hide()

    def on_close(self, _e=None) -> None:
        self.view._hint.hide()
        self.grab_release()
        self.destroy()


class _Section(tk.Frame):
    """Раздел списка: заголовок (свернуть, название, число, кнопки) и строки серверов. Раздел подписки — с её
    кнопками и временем загрузки."""

    def __init__(self, master, view: "SubscriptionsView", plan: _Plan) -> None:
        super().__init__(master, bg=BG)
        self.view, self.ctrl, self.plan = view, view._win.ctrl, plan
        self.collapsed = plan.head and plan.key in self.ctrl.store.collapsed
        self.cache = Cache()
        self.limit = _FIRST  # строк с виджетами; растёт при прокрутке (grow), не уменьшается
        self.shown: list[Server] = []
        self.meta: Line | None = None
        self.build()

    # --- построение ---

    def build(self) -> None:
        plan = self.plan
        # Без заголовка head пуст: высота 0, но остаётся опорой порядка pack (after=self.head).
        self.head = head = frame(self, PANEL)
        head.pack(fill="x")
        if plan.head:
            self.arrow = label(head, "▸" if self.collapsed else "▾", 11, MUTED, cursor="hand2")
            self.arrow.pack(side="left", padx=px(10, 4), pady=px(8))
            if plan.cc:
                label(head, image=flag(plan.cc)).pack(side="left", padx=px(0, 6))
            self.title_lbl = label(head, "", 11, bold=True, cursor="hand2")
            self.title_lbl.pack(side="left")
            self.count_lbl = label(head, "", 10, MUTED)
            self.count_lbl.pack(side="left", padx=px(8))
            for w in (self.arrow, self.title_lbl, self.count_lbl):
                w.bind("<Button-1>", self.on_toggle)
            if plan.sub_id:
                button(head, "", self.on_menu, "tool", "more", T.hint.sub_menu).pack(side="right", padx=px(0, 6))
                if plan.sub_id != MANUAL:
                    button(head, "", self.on_refresh, "tool", "refresh", T.hint.sub_refresh).pack(side="right")
            button(head, "", self.on_ping_all, "tool", "ping", T.hint.sub_ping).pack(
                side="right", padx=px(0, 0 if plan.sub_id else 6))
            if plan.sub_id:
                self.meta = Line(head, "", 9, MUTED)
                self.meta.pack(side="left", fill="x", expand=True)

        # Разделители строк — фон body в зазорах между ними. filler — место строк, ещё не созданных.
        self.body = frame(self, BORDER)
        self.filler = frame(self, CARD)
        self.empty = label(self, "", 10, MUTED, bg=CARD, pady=px(10))
        self.rows = Keyed(self.body, _by_id, self._new_row, _ServerRow.set_server, fill="x", pady=(0, 1))

    def _new_row(self, server: Server) -> _ServerRow:
        return _ServerRow(self.body, self, server)

    def rebuild(self) -> None:
        """Строки по серверам раздела, поиску, фильтру и сортировке: создаются только строки новых серверов."""
        servers, view = self.plan.servers, self.view
        shown = view._shown(servers)
        if self.plan.head:
            narrowed = len(shown) != len(servers)
            self.cache.set(self.title_lbl, text=self.plan.title)
            self.cache.set(self.count_lbl, text=T.section.count.format(shown=len(shown), total=len(servers))
                           if narrowed else str(len(shown)))
        self.show_meta()
        self.shown = shown
        self.cache.set(self.empty, text=T.section.not_found if servers else T.section.no_servers)
        self.show_rows()
        self.refresh_rows()

    def show_rows(self) -> None:
        """Первые limit строк. Frame без показанных дочерних виджетов сохраняет прежнюю высоту — пустой body
        прячется целиком."""
        if self.collapsed:
            for w in (self.body, self.filler, self.empty):
                w.pack_forget()
            return
        self.rows.sync(self.shown, keep=[s.id for s in self.plan.servers], limit=self.limit)
        if self.shown:
            self.empty.pack_forget()
            self.body.pack(fill="x", after=self.head)
        else:
            self.body.pack_forget()
            self.empty.pack(fill="x", after=self.head)
        self.fill()

    def fill(self) -> None:
        """filler высотой с ещё не созданные строки: полоса прокрутки сразу соответствует всему списку."""
        if height := self.rows.pending * self.view._row_h:
            self.cache.set(self.filler, height=height)
            self.filler.pack(fill="x", after=self.body)
        else:
            self.filler.pack_forget()

    def grow(self, edge: int, budget: int) -> int:
        """Строки до edge (низ области в координатах ScrollFrame.body), не больше budget новых → сколько создано."""
        if self.collapsed or not self.rows.pending:
            return 0
        want = ceil((edge - self.winfo_y() - self.body.winfo_y()) / self.view._row_h)
        added = min(want - self.limit, budget, self.rows.pending)
        if added <= 0:
            return 0
        self.limit += added
        self.show_rows()
        self.refresh_rows()
        return added

    def show_meta(self) -> None:
        """Раздел подписки: идёт загрузка или когда она была."""
        if not self.meta:
            return
        sub = self.ctrl.store.subscription(self.plan.sub_id)
        if self.plan.sub_id in self.view._busy:
            text = T.section.busy
        elif sub and sub.updated:
            text = T.section.updated.format(ago=_ago(time.time() - sub.updated))
        else:
            text = ""
        self.meta.show(text)

    def refresh_rows(self) -> None:
        view, pings = self.view, self.ctrl.pings.ms
        target = view._target.name if view._target else ""
        for row in self.rows.widgets.values():
            s = row.server
            row.set_state(s.id in view._live, pings.get(s.id, False), target, view._inside.get(s.id, ""))

    def update_ping(self, server_id: str) -> None:
        if row := self.rows.widgets.get(server_id):
            row.show_ping(self.ctrl.pings.ms.get(server_id, False))

    # --- обработчики ---

    def on_toggle(self, _e=None) -> None:
        self.collapsed = not self.collapsed
        self.cache.set(self.arrow, text="▸" if self.collapsed else "▾")
        self.ctrl.set_collapsed(self.plan.key, self.collapsed)
        self.rebuild()

    def on_refresh(self) -> None:
        self.ctrl.refresh(self.plan.sub_id)

    def on_ping_all(self) -> None:
        self.ctrl.ping(self.view._shown(self.plan.servers))

    def on_menu(self) -> None:
        view = self.view
        if self.plan.sub_id == MANUAL:
            popup(self, [(T.section.menu_add_links, view._on_add_links)])
            return
        sub = self.ctrl.store.subscription(self.plan.sub_id)
        popup(self, [
            (T.section.menu_refresh, self.on_refresh),
            (T.section.menu_edit, lambda: view._on_edit(sub)),
            (T.section.menu_copy_url, lambda: view._win.on_copy(sub.url)),
            "-",
            (T.section.menu_delete, lambda: view._on_delete(sub)),
        ])


class SubscriptionsView(tk.Frame):
    """Список серверов. Разделы перестраиваются по событиям контроллера и действиям пользователя: поиск,
    группировка, сортировка, фильтр. Пинг меняет только свою ячейку — порядок строк от него не зависит."""

    def __init__(self, master, win: "MainWindow") -> None:
        super().__init__(master, bg=BG)
        self._win = win
        self._filter = ""
        self._search_job = None
        self._busy: set[str] = set()  # id подписок, которые сейчас загружаются
        self._row_h = px(_ROW_H) + 1  # строка с разделителем
        self._live: set[str] = set()  # id серверов, рабочих во включённых группах: строка выделена
        self._target: Group | None = None  # выбранная группа: в неё добавляет кнопка строки
        self._inside: dict[str, str] = {}  # id сервера выбранной группы → _OWN / _VIA_SUB
        self._members: tuple = ()  # состав групп, по которому построены разделы группировки по группам
        self._hint = Hint()
        self._build()
        self.after(30000, self._on_tick)

    # --- построение ---

    def _build(self) -> None:
        view = self._win.ctrl.store.view
        header(self, T.subs.title, (T.subs.add_sub, self._on_add_subscription, "accent"),
               (T.subs.add_links, self._on_add_links), (T.subs.refresh, self._on_refresh_all, "", "refresh"),
               (T.subs.ping, self._on_ping_all, "", "ping")).pack(fill="x", padx=px(18), pady=px(16, 10))
        tools = frame(self)
        tools.pack(fill="x", padx=px(18), pady=px(0, 10))
        label(tools, T.view.grouping, 9, MUTED).pack(side="left", padx=px(0, 8))
        self._grouping = tk.StringVar(value=view.grouping)
        choice(tools, list(_GROUPINGS), self._grouping, self._on_grouping).pack(side="left", padx=px(0, 12))
        self._alive = tk.BooleanVar(value=view.alive)
        toggle(tools, T.view.alive, self._alive, self._on_alive).pack(side="left")
        self._search = entry(self, placeholder=T.subs.search)
        self._search.pack(fill="x", padx=px(18), pady=px(0, 10))
        self._search.bind("<KeyRelease>", self._on_search)
        self._search.bind("<Escape>", self._on_search_clear)

        self._box = ScrollFrame(self)
        self._box.pack(fill="both", expand=True, padx=px(12, 0), pady=px(0, 8))
        self._box.watch(self._on_view)
        self._build_columns()

        self.bind_class(_ROW, "<Button-1>", lambda e: self._on_row(e, _ServerRow.on_click))
        self.bind_class(_ROW, "<Button-3>", lambda e: self._on_row(e, _ServerRow.on_menu))
        self.bind_class(_ROW, "<Enter>", lambda e: self._on_row(e, _ServerRow.on_enter))
        self.bind_class(_ROW, "<Leave>", lambda e: self._on_row(e, _ServerRow.on_leave))
        self.bind_class(_BTN, "<Button-1>", self._on_button)
        self.bind_class(_BTN, "<Enter>", lambda e: self._on_button_hover(e, True))
        self.bind_class(_BTN, "<Leave>", lambda e: self._on_button_hover(e, False))
        self._empty = label(self._box.body, T.subs.empty, color=MUTED, justify="left")
        self._sections = Keyed(self._box.body, _plan_key, self._new_section, self._show_section,
                               fill="x", pady=px(0, 12), padx=px(0, 10))

    def _build_columns(self) -> None:
        """Заголовок колонок над списком: справа отступ на полосу прокрутки и отступ разделов."""
        head = self._head = frame(self)
        head.pack(fill="x", padx=(px(12), px(10) + self._box.bar_width()), pady=px(0, 4), before=self._box)
        self._sort_name = Line(head, "", 9, GREY)
        self._sort_ping = Line(head, "", 9, GREY)
        self._sort_ping.configure(anchor="e")
        self._sort_name.configure(cursor="hand2")
        self._sort_ping.configure(cursor="hand2")
        self._sort_name.bind("<Button-1>", self._on_sort_name)
        self._sort_ping.bind("<Button-1>", self._on_sort_ping)
        self._head_cells = [frame(head, width=px(3)), frame(head, width=1), self._sort_name,
                            Line(head, T.view.col_sub, 9, GREY), frame(head, width=1), self._sort_ping,
                            frame(head, width=1)]
        self._show_columns()

    def _show_columns(self) -> None:
        view = self._win.ctrl.store.view
        mark = T.view.sort_mark
        self._sort_name.show(T.view.col_server + (mark if view.sort == "name" else ""))
        self._sort_ping.show(T.view.col_ping + (mark if view.sort == "ping" else ""))
        _columns(self._head, self._show_sub())
        _put(self._head_cells, self._show_sub())

    def _show_sub(self) -> bool:
        return self._win.ctrl.store.view.grouping != "sub"

    def _new_section(self, plan: _Plan) -> _Section:
        return _Section(self._box.body, self, plan)

    def _show_section(self, sec: _Section, plan: _Plan) -> None:
        sec.plan = plan
        try:
            sec.rebuild()
        except Exception:  # noqa: BLE001 — сбой одного раздела не скрывает остальные
            self._win.report_callback_exception(*sys.exc_info())

    def _plans(self) -> list[_Plan]:
        """Разделы текущей группировки, без фильтров: число «показано из» считает раздел."""
        ctrl = self._win.ctrl
        store, by = ctrl.store, ctrl.store.view.grouping
        if by == "sub":
            return [_Plan(sid, source_title(ctrl, sid), store.servers.get(sid, []), sub_id=sid)
                    for sid in store.sources()]
        servers = [s for sid in store.sources() for s in store.servers.get(sid, [])]
        if by == "group":
            plans = [_Plan(f"group:{g.id}", g.name, found) for g in store.groups if (found := store.servers_of(g))]
            grouped = {s.id for p in plans for s in p.servers}
            rest = [s for s in servers if s.id not in grouped]
            return plans + ([_Plan("group:", T.view.no_group, rest)] if rest else [])
        if by in ("country", "proto"):
            buckets: dict[str, list[Server]] = {}
            for s in servers:
                buckets.setdefault(split_flag(s.name)[0] if by == "country" else _parts(s)[0], []).append(s)
            if by == "proto":
                return [_Plan(f"proto:{k}", k, buckets[k]) for k in sorted(buckets)]
            titles = {k: _country(k, v) for k, v in buckets.items()}
            return [_Plan(f"country:{k}", titles[k], buckets[k], cc=k)
                    for k in sorted(buckets, key=lambda k: (not k, titles[k].casefold()))]
        return [_Plan("none", "", servers, head=False)] if servers else []

    def _shown(self, servers: list[Server]) -> list[Server]:
        """Серверы раздела после поиска (имя, адрес, протокол), фильтра «только доступные» и сортировки."""
        view, pings = self._win.ctrl.store.view, self._win.ctrl.pings.ms
        q = self._filter.lower()
        out = [s for s in servers if q in s.name.lower() or q in s.address.lower() or q in s.label.lower()] \
            if q else list(servers)
        if view.alive:
            out = [s for s in out if _ping_key(pings.get(s.id))[0] == 0]
        if view.sort == "name":
            out.sort(key=_name_key)
        elif view.sort == "ping":
            out.sort(key=lambda s: _ping_key(pings.get(s.id)))
        return out

    def rebuild(self) -> None:
        self._find_state()
        store = self._win.ctrl.store
        self._members = self._group_members() if store.view.grouping == "group" else ()
        self._sections.sync(self._plans())
        if store.sources():
            self._empty.pack_forget()
        else:
            self._empty.pack(anchor="w", pady=px(20), padx=px(6))

    def rebuild_section(self, sub_id: str) -> None:
        """Серверы подписки обновились: в группировке по подписке — только её раздел."""
        store = self._win.ctrl.store
        if store.view.grouping == "sub" and (sec := self._sections.widgets.get(sub_id)):
            self._find_state()
            sec.plan = replace(sec.plan, servers=store.servers.get(sub_id, []))
            sec.rebuild()
        else:
            self.rebuild()

    def refresh_groups(self) -> None:
        """Кнопки добавления в выбранную группу и подсветка рабочих серверов. В группировке по группам смена состава — новые разделы."""
        if self._win.ctrl.store.view.grouping == "group" and self._group_members() != self._members:
            self.rebuild()
            return
        self._find_state()
        for sec in self._sections.widgets.values():
            sec.refresh_rows()

    def _group_members(self) -> tuple:
        store = self._win.ctrl.store
        return tuple((g.id, g.name, tuple(s.id for s in store.servers_of(g))) for g in store.groups)

    def _find_state(self) -> None:
        """Рабочие серверы включённых групп и состав выбранной группы: один проход на все строки."""
        store = self._win.ctrl.store
        self._live = {s.id for g in store.groups if g.enabled and (s := store.resolve(g))}
        self._target, self._inside = store.selected_group(), {}
        if g := self._target:
            self._inside = dict.fromkeys((s.id for s in store.servers_of(g)), _VIA_SUB)  # servers_of уточняет id
            self._inside.update((m.server_id, _OWN) for m in g.members if m.server_id in self._inside)

    def select(self, group_id: str) -> None:
        """Выбрать группу: клик по метке или карточке группы."""
        self._win.ctrl.select_group(group_id)
        self.refresh_groups()
        self._win.groups.refresh()

    def update_ping(self, server_id: str) -> None:
        for sec in self._sections.widgets.values():
            sec.update_ping(server_id)

    def set_busy(self, sub_id: str, busy: bool) -> None:
        if busy:
            self._busy.add(sub_id)
        else:
            self._busy.discard(sub_id)
        for sec in self._sections.widgets.values():
            if sec.plan.sub_id == sub_id:
                sec.show_meta()

    def _on_server_menu(self, server: Server) -> None:
        """Меню сервера: у строки (правая кнопка и «⋯»)."""
        ctrl = self._win.ctrl
        store = ctrl.store
        own, target = store.sub_group(server.source), store.selected_group()
        others = [g for g in store.groups if all(s.id != server.id for s in store.servers_of(g))]
        single = target and store.member(target, server)   # сервер в группе отдельно, а не всей подпиской
        manual = server.source == MANUAL
        popup(self, [
            own and (T.section.connect.format(group=own.name), lambda: self._on_connect(server)),
            (T.section.open_new, lambda: self._on_open(server)),
            others and (T.section.add_to, [(g.name, lambda g=g: self._on_add_to(g, server)) for g in others]),
            single and (T.section.remove_from.format(group=target.name), lambda: self._on_remove_from(target, server)),
            (T.section.check_ping, lambda: self._on_ping(server)),
            not server.is_json and (T.section.copy_link, lambda: self._win.on_copy(server.raw)),
            manual and "-",
            manual and (T.section.delete, lambda: self._on_delete_server(server)),
        ])

    # --- обработчики ---

    def _on_tick(self) -> None:
        """«обновлено N назад» в заголовках подписок."""
        for sec in self._sections.widgets.values():
            sec.show_meta()
        self.after(30000, self._on_tick)

    def _on_row(self, e, method) -> None:
        """Событие с тегом _ROW → метод строки, в которую оно пришло."""
        if row := owner(e.widget, _ServerRow):
            method(row, e)

    def _on_button(self, e) -> str:
        """Нажатие кнопки строки (тег _BTN); "break" не пускает его в строку."""
        self._hint.hide()
        if (row := owner(e.widget, _ServerRow)) and (action := row.actions.get(e.widget)):
            action[0](row)
        return "break"

    def _on_button_hover(self, e, on: bool) -> None:
        if (row := owner(e.widget, _ServerRow)) and (action := row.actions.get(e.widget)):
            row.hot = e.widget if on else None
            row.paint()
            if on:
                self._hint.show(e.widget, action[1])
            else:
                self._hint.hide()

    def _on_view(self) -> None:
        """Ленивые строки: создаются, когда до них остаётся меньше высоты видимой области."""
        top, bottom = self._box.view()
        budget = _CHUNK
        for sec in list(self._sections.widgets.values()):
            budget -= sec.grow(2 * bottom - top, budget)
        if budget <= 0:  # остальное — следующим проходом, между ними Tk обрабатывает ввод
            self.after(1, self._on_view)

    def _on_grouping(self) -> None:
        self._win.ctrl.set_view(grouping=self._grouping.get())
        self._show_columns()
        self.rebuild()

    def _on_alive(self) -> None:
        self._win.ctrl.set_view(alive=self._alive.get())
        self.rebuild()

    def _on_sort_name(self, _e=None) -> None:
        self._on_sort("name")

    def _on_sort_ping(self, _e=None) -> None:
        self._on_sort("ping")

    def _on_sort(self, key: str) -> None:
        """Повторный клик по той же колонке — исходный порядок подписки."""
        self._win.ctrl.set_view(sort="" if self._win.ctrl.store.view.sort == key else key)
        self._show_columns()
        self.rebuild()

    def _on_search(self, _e=None) -> None:
        if self._search_job:
            self.after_cancel(self._search_job)
        self._search_job = self.after(250, self._on_search_pause)

    def _on_search_clear(self, _e=None) -> None:
        self._search.delete(0, "end")
        self._on_search()

    def _on_search_pause(self) -> None:
        self._filter = self._search.get().strip()
        self.rebuild()

    def _on_connect(self, server: Server) -> None:
        self._win.ctrl.connect(server)

    def _on_open(self, server: Server) -> None:
        self._win.ctrl.group_from(server.source, server)

    def _on_add_to(self, g: Group, server: Server) -> None:
        self._win.ctrl.add_to_group(g.id, server)

    def _on_add(self, server: Server) -> None:
        """Кнопка строки: добавить в выбранную группу или убрать, если сервер в ней отдельно; групп нет — новая."""
        ctrl = self._win.ctrl
        if not (g := ctrl.store.selected_group()):
            self._on_new_group(server)
        elif ctrl.store.member(g, server):
            ctrl.remove_from_group(g.id, server)
        else:
            ctrl.add_to_group(g.id, server)

    def _on_add_menu(self, server: Server, anchor: tk.Widget) -> None:
        self._hint.hide()
        _AddMenu(self, server, anchor)

    def _on_add_use(self, g: Group, server: Server) -> None:
        """Добавить в группу и сделать рабочим: группа выбирается, порт включается (нет порта — свободный)."""
        self._win.ctrl.select_group(g.id)
        self._win.ctrl.choose(g.id, server, start=True)

    def _on_new_group(self, server: Server) -> None:
        """Группа из одного сервера с его именем, со свободным портом, включённая."""
        self._win.ctrl.add_group(split_flag(server.name)[1] or server.name,
                                 [Member(server.source, server.id, server.name)], server, start=True)

    def _on_remove_from(self, g: Group, server: Server) -> None:
        self._win.ctrl.remove_from_group(g.id, server)

    def _on_ping(self, server: Server) -> None:
        self._win.ctrl.ping([server])

    def _on_delete_server(self, server: Server) -> None:
        self._win.ctrl.remove_manual_server(server.id)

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
        servers = {s.id: s for plan in self._plans() for s in self._shown(plan.servers)}  # по группам — с повторами
        self._win.ctrl.ping(list(servers.values()))
