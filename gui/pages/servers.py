"""Страница «Серверы»: поиск, группировка и сортировка, разделы со строками серверов и метками выбранной группы
(закреплён, свободный). Разделы и строки — один список (ui/servers.slint)."""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import TYPE_CHECKING

import slint

from app.state.models import Group, Subscription
from app.state.catalog import MANUAL
from common.parser.models import Server
from gui.kit.flags import flag
from gui.kit.menu import Item
from common.texts import T
from gui.kit.theme import GREEN, GREY, MUTED, YELLOW, ping_text, plain, split_flag
from gui.kit.ui import SEARCH_PAUSE, Rows
from gui.present import ago, group_title, source_title
from .groups.shared import undo_free

if TYPE_CHECKING:
    from gui.window import MainWindow

_META_TICK = timedelta(seconds=30)
_WORD = re.compile(r"[^\W\d_]+")


@dataclass
class _Plan:
    """Раздел списка. key — ключ Store.collapsed: id подписки или «группировка:ключ»."""
    key: str
    title: str
    servers: list[Server]
    sub_id: str = ""   # раздел подписки: её кнопки в заголовке
    cc: str = ""       # раздел страны: флаг в заголовке
    head: bool = True  # без группировки заголовка нет


def _parts(s: Server) -> tuple[str, str, str]:
    """Протокол, транспорт, защита из Server.label; у xray-JSON с балансировщиком протокол — BALANCER."""
    parts = s.label.split(" / ")
    proto = "BALANCER" if "BALANCER" in parts else parts[0]
    return proto, *(parts[1:3] + ["—", "—"])[:2]


def _name_key(s: Server) -> str:
    return split_flag(s.name)[1].casefold()


def _ping_key(ms: int | None, desc: bool = False) -> tuple[int, int]:
    """Ответившие — по возрастанию (desc — по убыванию), остальные (не проверен, идёт проверка, недоступен) —
    в конце при любом направлении."""
    return (0, -ms if desc else ms) if isinstance(ms, int) and ms >= 0 else (1, 0)


def _country(cc: str, servers: list[Server]) -> str:
    """Название раздела страны: первое слово, общее у имён всех её серверов («Германия-1», «Германия-2»),
    иначе код страны."""
    if not cc:
        return T.view.no_country
    words = {m.group(0) if (m := _WORD.search(split_flag(s.name)[1])) else "" for s in servers}
    return words.pop() if len(words) == 1 and "" not in words else cc


def _row(**fields: object) -> dict:
    """Строка модели ServerRow: все поля структуры, заданы — fields."""
    return {"kind": "row", "key": "", "flag": flag(""), "has_flag": False, "title": "", "count": "", "meta": "",
            "collapsed": False, "sub": False, "name": "", "proto": "", "source": "", "ping": "",
            "ping_tone": MUTED, "live": False, "mark": "", "mark_kind": "", "json": False, **fields}


class ServersPage:
    """Порядок строк (поиск, фильтр, сортировка) считается в rebuild — по действиям пользователя и обновлению
    подписок. Пинг меняет только свою ячейку, состояние групп — подсветку и метки."""

    def __init__(self, win: "MainWindow") -> None:
        self._win = win
        self._rows = Rows()
        self._sections: list[tuple[_Plan, list[Server]]] = []  # раздел и его серверы после фильтров и сортировки
        self._index: dict[str, list[int]] = {}  # id сервера → его строки (по группам сервер бывает в нескольких)
        self._servers: dict[str, Server] = {}   # id сервера → сервер из показанных строк
        self._filter = ""
        self._busy: set[str] = set()  # id подписок, которые сейчас загружаются
        self._target: Group | None = None  # цель клика (_target_group): её серверы помечены, рабочий выделен
        self._marks: dict[tuple[str, str], str] = {}  # (подписка, id сервера) выбранной группы → pinned / free
        self._members: tuple = ()  # состав групп, по которому построены разделы группировки по группам
        view, g = win.ctrl.store.view, win.ui.Servers
        g.rows = self._rows
        g.grouping, g.alive, g.sort = view.grouping, view.alive, view.sort
        win.bind(g, search_edited=self._on_search, grouping_changed=self._on_grouping, alive_changed=self._on_alive,
                 sort_by=self._on_sort, add_sub=self._on_add_subscription,
                 refresh_all=self._on_refresh_all, ping_all=self._on_ping_all, toggle=self._on_toggle,
                 head_ping=self._on_head_ping, head_refresh=self._on_head_refresh, head_menu=self._on_head_menu,
                 connect=self._on_connect, ping=self._on_ping, copy=self._on_copy, menu=self._on_server_menu)
        self._search_timer = slint.Timer()
        self._meta_timer = slint.Timer()
        self._meta_timer.start(slint.TimerMode.Repeated, _META_TICK, self._on_tick)

    # --- построение ---

    def _plans(self) -> list[_Plan]:
        """Разделы текущей группировки, без фильтров: число «показано из» считает раздел."""
        ctrl = self._win.ctrl
        store, by = ctrl.store, ctrl.store.view.grouping
        if by == "sub":
            return [_Plan(sid, source_title(ctrl, sid), store.catalog.servers.get(sid, []), sub_id=sid)
                    for sid in store.catalog.sources()]
        servers = [s for sid in store.catalog.sources() for s in store.catalog.servers.get(sid, [])]
        if by == "group":
            plans = [_Plan(f"group:{g.id}", group_title(g), found) for g in store.groups
                     if (found := store.catalog.servers_of(g))]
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
        key, desc = view.sort.removeprefix("-"), view.sort.startswith("-")
        if key == "name":
            out.sort(key=_name_key, reverse=desc)
        elif key == "ping":
            out.sort(key=lambda s: _ping_key(pings.get(s.id), desc))
        elif key == "source":   # внутри подписки — её порядок (сортировка устойчива и с reverse)
            titles = {sid: source_title(self._win.ctrl, sid).casefold() for sid in {s.source for s in out}}
            out.sort(key=lambda s: titles[s.source], reverse=desc)
        return out

    def rebuild(self) -> None:
        self._find_state()
        store = self._win.ctrl.store
        self._members = self._group_members() if store.view.grouping == "group" else ()
        self._sections = [(p, self._shown(p.servers)) for p in self._plans()]
        self._win.ui.Servers.empty = not store.catalog.sources()
        self._draw()

    def rebuild_section(self, sub_id: str) -> None:
        """Серверы подписки обновились: в группировке по подписке пересчитывается только её раздел."""
        store = self._win.ctrl.store
        i = next((i for i, (p, _) in enumerate(self._sections) if p.sub_id == sub_id), -1)
        if store.view.grouping != "sub" or i < 0:
            self.rebuild()
            return
        plan = replace(self._sections[i][0], servers=store.catalog.servers.get(sub_id, []))
        self._sections[i] = (plan, self._shown(plan.servers))
        self._find_state()
        self._draw()

    def refresh_groups(self) -> None:
        """Кнопки добавления в выбранную группу и подсветка рабочих серверов. В группировке по группам смена
        состава — новые разделы."""
        if self._win.ctrl.store.view.grouping == "group" and self._group_members() != self._members:
            self.rebuild()
            return
        self._find_state()
        self._draw()

    def reveal(self, server_id: str) -> None:
        """Прокрутка к строке сервера: его свёрнутый раздел раскрывается, поиск, который его скрыл, сбрасывается."""
        if server_id not in self._index:
            ctrl = self._win.ctrl
            for plan, _ in self._sections:
                if plan.key in ctrl.store.collapsed and any(s.id == server_id for s in plan.servers):
                    ctrl.set_collapsed(plan.key, False)
            self._filter = self._win.ui.Servers.search = ""
            self.rebuild()
        if rows := self._index.get(server_id):
            self._win.ui.Servers.reveal = rows[0]

    def _draw(self) -> None:
        store = self._win.ctrl.store
        rows: list[dict] = []
        self._index, self._servers = {}, {}
        for plan, shown in self._sections:
            collapsed = plan.head and plan.key in store.collapsed
            if plan.head:
                rows.append(self._head(plan, shown, collapsed))
            if collapsed:
                continue
            if not shown:
                rows.append(_row(kind="empty", title=T.section.not_found if plan.servers else T.section.no_servers))
            for s in shown:
                self._index.setdefault(s.id, []).append(len(rows))
                self._servers[s.id] = s
                rows.append(self._server_row(s))
        self._rows.show(rows)

    def _head(self, plan: _Plan, shown: list[Server], collapsed: bool) -> dict:
        count = str(len(shown)) if len(shown) == len(plan.servers) else \
            T.section.count.format(shown=len(shown), total=len(plan.servers))
        return _row(kind="head", key=plan.key, title=plan.title, count=count, meta=self._meta(plan.sub_id),
                    collapsed=collapsed, sub=bool(plan.sub_id) and plan.sub_id != MANUAL,
                    flag=flag(plan.cc), has_flag=bool(plan.cc))

    def _meta(self, sub_id: str) -> str:
        """Раздел подписки: идёт загрузка или когда она была."""
        if not sub_id:
            return ""
        if sub_id in self._busy:
            return T.section.busy
        sub = self._win.ctrl.store.catalog.subscription(sub_id)
        return T.section.updated.format(ago=ago(time.time() - sub.updated)) if sub and sub.updated else ""

    def _server_row(self, s: Server) -> dict:
        cc, name = split_flag(s.name)
        ping, ping_tone = ping_text(self._win.ctrl.pings.ms.get(s.id, False))
        kind = self._marks.get((s.source, s.id), "")
        target = group_title(self._target) if self._target else ""
        mark = (T.section.mark_free.format(group=target) if kind == "free" else target) if kind else ""
        live = bool(kind) and self._target.working == s.id
        return _row(key=s.id, flag=flag(cc), name=name or s.name, proto=" / ".join(p for p in _parts(s) if p != "—"),
                    source=source_title(self._win.ctrl, s.source), ping=ping, ping_tone=ping_tone, live=live,
                    mark=mark, mark_kind=kind, json=s.is_json)

    def update_ping(self, server_id: str) -> None:
        ping, ping_tone = ping_text(self._win.ctrl.pings.ms.get(server_id, False))
        for i in self._index.get(server_id, []):
            self._rows.put(i, {**self._rows.items[i], "ping": ping, "ping_tone": ping_tone})

    def set_busy(self, sub_id: str, busy: bool) -> None:
        if busy:
            self._busy.add(sub_id)
        else:
            self._busy.discard(sub_id)
        self._win.later(self._draw)

    def _group_members(self) -> tuple:
        store = self._win.ctrl.store
        return tuple((g.id, g.name, tuple(s.id for s in store.catalog.servers_of(g))) for g in store.groups)

    def _target_group(self) -> Group | None:
        """Цель клика по серверу: выбранная автогруппа или выбранная группа."""
        return self._win.groups.autos.target() or self._win.ctrl.store.selected_group()

    def _find_state(self) -> None:
        """Серверы цели клика: один проход на все строки."""
        store = self._win.ctrl.store
        self._target, self._marks = self._target_group(), {}
        if g := self._target:
            store.catalog.locate(g)  # уточняет id ссылок
            self._marks = {(r.sub_id, r.server_id): "pinned" for r in g.pinned}
            if g.free:
                self._marks[(g.free.sub_id, g.free.server_id)] = "free"

    def _server_menu(self, server: Server) -> None:
        """Меню сервера: правая кнопка по строке и «⋯»."""
        ctrl, win = self._win.ctrl, self._win
        store = ctrl.store
        target = self._target_group()
        if target and target.locked:
            target = None
        ref = target and not target.auto and store.catalog.ref_of(target, server)
        pin_to = [g for g in store.groups.manual()
                  if not g.locked and all(r.server_id != server.id for r in g.pinned)]
        manual = server.source == MANUAL
        win.menu([
            target and Item(T.section.connect.format(group=group_title(target)), lambda: self._on_connect(server.id),
                            dot=GREEN if ctrl.ports.group_up(target) else GREY),
            (T.section.pin_to, [*((group_title(g), lambda g=g: self._on_pin_to(g, server)) for g in pin_to), "-",
                                (T.section.new_group, lambda: self._on_new_group(server))]),
            ref and (T.section.remove_from.format(group=group_title(target)),
                     lambda: self._on_remove_from(target, server)),
            "-",
            (T.section.check_ping, lambda: self._on_ping(server.id)),
            not server.is_json and (T.section.copy_link, lambda: win.on_copy(server.raw)),
            manual and "-",
            manual and (T.section.delete, lambda: self._on_delete_server(server)),
        ], plain(split_flag(server.name)[1] or server.name))

    def _head_menu(self, sub_id: str) -> None:
        win = self._win
        if not (sub := win.ctrl.store.catalog.subscription(sub_id)):
            return
        win.menu([
            (T.section.menu_refresh, lambda: self._on_head_refresh(sub_id)),
            (T.section.menu_edit, lambda: self._on_edit(sub)),
            (T.section.menu_copy_url, lambda: win.on_copy(sub.url)),
            "-",
            (T.section.menu_delete, lambda: self._on_delete(sub)),
        ], sub.name)

    # --- обработчики ---

    def _on_tick(self) -> None:
        """«обновлено N назад» в заголовках подписок."""
        self._draw()

    def _on_search(self, _text: str) -> None:
        self._search_timer.start(slint.TimerMode.SingleShot, SEARCH_PAUSE, self._on_search_pause)

    def _on_search_pause(self) -> None:
        self._filter = self._win.ui.Servers.search.strip()
        self.rebuild()

    def _on_grouping(self, key: str) -> None:
        self._win.ui.Servers.grouping = key
        self._win.ctrl.set_view(grouping=key)
        self.rebuild()

    def _on_alive(self, on: bool) -> None:
        self._win.ui.Servers.alive = on
        self._win.ctrl.set_view(alive=on)
        self.rebuild()

    def _on_sort(self, key: str) -> None:
        """Клики по колонке: по возрастанию, по убыванию («-key»), исходный порядок подписки."""
        cur = self._win.ctrl.store.view.sort
        view = self._win.ctrl.set_view(sort=f"-{key}" if cur == key else "" if cur == f"-{key}" else key)
        self._win.ui.Servers.sort = view.sort
        self.rebuild()

    def _on_toggle(self, key: str) -> None:
        ctrl = self._win.ctrl
        ctrl.set_collapsed(key, key not in ctrl.store.collapsed)
        self._draw()

    def _on_head_ping(self, key: str) -> None:
        servers = next((shown for plan, shown in self._sections if plan.key == key), [])
        if servers:
            self._win.ctrl.probe.ping(servers)

    def _on_head_refresh(self, sub_id: str) -> None:
        self._win.ctrl.subs.refresh(sub_id)

    def _on_head_menu(self, sub_id: str) -> None:
        self._head_menu(sub_id)

    def _on_connect(self, server_id: str) -> None:
        """Клик по серверу: сервер выбранной автогруппы, иначе свободный слот выбранной группы;
        заменённый свободный можно вернуть из тоста. Цели нет, а группы есть, или она заблокирована — подсказка."""
        if not (server := self._servers.get(server_id)):
            return
        store = self._win.ctrl.store
        if self._win.groups.autos.target():
            self._win.groups.autos.connect(server)
        elif not (g := store.selected_group()) and store.groups.manual():
            self._win.toast(T.section.no_target, YELLOW)
        elif g and g.locked:
            self._win.toast(T.section.locked.format(group=group_title(g)), YELLOW)
        elif change := self._win.ctrl.groups.connect(server):
            undo_free(self._win, change)

    def _on_ping(self, server_id: str) -> None:
        if server := self._servers.get(server_id):
            self._win.ctrl.probe.ping([server])

    def _on_copy(self, server_id: str) -> None:
        if server := self._servers.get(server_id):
            self._win.on_copy(server.raw)

    def _on_server_menu(self, server_id: str) -> None:
        if server := self._servers.get(server_id):
            self._server_menu(server)

    def _on_pin_to(self, g: Group, server: Server) -> None:
        self._win.ctrl.groups.add_pinned(g.id, server)

    def _on_new_group(self, server: Server) -> None:
        """Группа с этим сервером в свободном слоте, со свободным портом, включённая."""
        self._win.ctrl.groups.new(server)

    def _on_remove_from(self, g: Group, server: Server) -> None:
        self._win.ctrl.groups.remove_server(g.id, server.id)

    def _on_delete_server(self, server: Server) -> None:
        self._win.ctrl.subs.remove_manual_server(server.id)

    def _on_add_subscription(self) -> None:
        self._win.dialogs.subscription(self._on_save_new)

    def _on_save_new(self, sub: Subscription) -> None:
        self._win.ctrl.subs.add(sub)

    def _on_edit(self, sub: Subscription) -> None:
        self._win.dialogs.subscription(self._on_save_edited, sub)

    def _on_save_edited(self, sub: Subscription) -> None:
        self._win.ctrl.subs.update(sub)

    def _on_delete(self, sub: Subscription) -> None:
        self._win.confirm(T.subs.delete_title, T.subs.delete_ask.format(name=sub.name),
                          lambda: self._on_delete_confirmed(sub))

    def _on_delete_confirmed(self, sub: Subscription) -> None:
        self._win.ctrl.subs.remove(sub.id)

    def _on_refresh_all(self) -> None:
        if not self._win.ctrl.subs.refresh_all():
            self._win.toast(T.subs.refresh_busy, YELLOW)

    def _on_ping_all(self) -> None:
        servers = {s.id: s for _, shown in self._sections for s in shown}  # по группам — с повторами
        if not self._win.ctrl.probe.ping_all(list(servers.values())):
            self._win.toast(T.subs.ping_busy, YELLOW)
