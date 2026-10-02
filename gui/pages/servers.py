"""Страница «Серверы»: поиск, группировка и сортировка, разделы со строками серверов и кнопкой добавления
в выбранную группу. Разделы и строки — один список (ui/servers.slint)."""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import TYPE_CHECKING

import slint

from app.models import Group, Member, Subscription
from app.store import MANUAL
from common.parser.models import Server
from gui.kit.flags import flag
from gui.kit.texts import T
from gui.kit.theme import MUTED, ping_text, plain, split_flag
from gui.kit.ui import Rows
from gui.present import source_title

if TYPE_CHECKING:
    from gui.window import MainWindow

_SEARCH_PAUSE = timedelta(milliseconds=250)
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


def _row(**fields: object) -> dict:
    """Строка модели ServerRow: все поля структуры, заданы — fields."""
    return {"kind": "row", "key": "", "flag": flag(""), "has_flag": False, "title": "", "count": "", "meta": "",
            "collapsed": False, "sub": False, "refresh": False, "name": "", "proto": "", "source": "", "ping": "",
            "ping_tone": MUTED, "live": False, "target": "", "inside": False, "target_hint": "", "json": False,
            **fields}


class ServersPage:
    """Порядок строк (поиск, фильтр, сортировка) считается в rebuild — по действиям пользователя и обновлению
    подписок. Пинг меняет только свою ячейку, состояние групп — подсветку и кнопку добавления."""

    def __init__(self, win: "MainWindow") -> None:
        self._win = win
        self._rows = Rows()
        self._sections: list[tuple[_Plan, list[Server]]] = []  # раздел и его серверы после фильтров и сортировки
        self._index: dict[str, list[int]] = {}  # id сервера → его строки (по группам сервер бывает в нескольких)
        self._servers: dict[str, Server] = {}   # id сервера → сервер из показанных строк
        self._filter = ""
        self._busy: set[str] = set()  # id подписок, которые сейчас загружаются
        self._live: set[str] = set()  # id серверов, рабочих во включённых группах: строка выделена
        self._target: Group | None = None  # выбранная группа: в неё добавляет кнопка строки
        self._inside: dict[str, bool] = {}  # id сервера выбранной группы → добавлен отдельно (кнопка убирает)
        self._members: tuple = ()  # состав групп, по которому построены разделы группировки по группам
        view, g = win.ctrl.store.view, win.ui.Servers
        g.rows = self._rows
        g.grouping, g.alive, g.sort = view.grouping, view.alive, view.sort
        win.bind(g, search_edited=self._on_search, grouping_changed=self._on_grouping, alive_changed=self._on_alive,
                 sort_by=self._on_sort, add_sub=self._on_add_subscription, add_links=self._on_add_links,
                 refresh_all=self._on_refresh_all, ping_all=self._on_ping_all, toggle=self._on_toggle,
                 head_ping=self._on_head_ping, head_refresh=self._on_head_refresh, head_menu=self._on_head_menu,
                 connect=self._on_connect, add=self._on_add, ping=self._on_ping, copy=self._on_copy,
                 menu=self._on_server_menu)
        self._search_timer = slint.Timer()
        self._meta_timer = slint.Timer()
        self._meta_timer.start(slint.TimerMode.Repeated, _META_TICK, self._on_tick)

    # --- построение ---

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
        self._sections = [(p, self._shown(p.servers)) for p in self._plans()]
        self._win.ui.Servers.empty = not store.sources()
        self._draw()

    def rebuild_section(self, sub_id: str) -> None:
        """Серверы подписки обновились: в группировке по подписке пересчитывается только её раздел."""
        store = self._win.ctrl.store
        i = next((i for i, (p, _) in enumerate(self._sections) if p.sub_id == sub_id), -1)
        if store.view.grouping != "sub" or i < 0:
            self.rebuild()
            return
        plan = replace(self._sections[i][0], servers=store.servers.get(sub_id, []))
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
                    collapsed=collapsed, sub=bool(plan.sub_id), refresh=bool(plan.sub_id) and plan.sub_id != MANUAL,
                    flag=flag(plan.cc), has_flag=bool(plan.cc))

    def _meta(self, sub_id: str) -> str:
        """Раздел подписки: идёт загрузка или когда она была."""
        if not sub_id:
            return ""
        if sub_id in self._busy:
            return T.section.busy
        sub = self._win.ctrl.store.subscription(sub_id)
        return T.section.updated.format(ago=_ago(time.time() - sub.updated)) if sub and sub.updated else ""

    def _server_row(self, s: Server) -> dict:
        cc, name = split_flag(s.name)
        ping, ping_tone = ping_text(self._win.ctrl.pings.ms.get(s.id, False))
        target = self._target.name if self._target else ""
        inside = s.id in self._inside
        if not target:
            hint = T.hint.new_group
        elif inside:
            hint = T.hint.in_group if self._inside[s.id] else T.hint.in_group_sub
        else:
            hint = T.hint.add_to
        return _row(key=s.id, flag=flag(cc), name=name or s.name, proto=" / ".join(p for p in _parts(s) if p != "—"),
                    source=source_title(self._win.ctrl, s.source), ping=ping, ping_tone=ping_tone,
                    live=s.id in self._live, target=plain(target) or T.section.new_group, inside=inside,
                    target_hint=hint.format(group=plain(target)), json=s.is_json)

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
        return tuple((g.id, g.name, tuple(s.id for s in store.servers_of(g))) for g in store.groups)

    def _find_state(self) -> None:
        """Рабочие серверы включённых групп и состав выбранной группы: один проход на все строки."""
        store = self._win.ctrl.store
        self._live = {s.id for g in store.groups if g.enabled and (s := store.resolve(g))}
        self._target, self._inside = store.selected_group(), {}
        if g := self._target:
            self._inside = dict.fromkeys((s.id for s in store.servers_of(g)), False)  # servers_of уточняет id
            self._inside.update((m.server_id, True) for m in g.members if m.server_id in self._inside)

    def _server_menu(self, server: Server) -> None:
        """Меню сервера: правая кнопка по строке и «⋯»."""
        ctrl, win = self._win.ctrl, self._win
        store = ctrl.store
        own, target = store.sub_group(server.source), store.selected_group()
        others = [g for g in store.groups if all(s.id != server.id for s in store.servers_of(g))]
        single = target and store.member(target, server)   # сервер в группе отдельно, а не всей подпиской
        manual = server.source == MANUAL
        win.menu([
            own and (T.section.connect.format(group=own.name), lambda: self._on_connect(server.id)),
            (T.section.open_new, lambda: self._on_open(server)),
            (T.section.add_to, [(g.name, lambda g=g: self._on_add_to(g, server)) for g in others]),
            (T.hint.add_use, [(g.name, lambda g=g: self._on_add_use(g, server), g is target)
                              for g in store.groups]),
            (T.section.new_group, lambda: self._on_new_group(server)),
            single and (T.section.remove_from.format(group=target.name), lambda: self._on_remove_from(target, server)),
            "-",
            (T.section.check_ping, lambda: self._on_ping(server.id)),
            not server.is_json and (T.section.copy_link, lambda: win.on_copy(server.raw)),
            manual and "-",
            manual and (T.section.delete, lambda: self._on_delete_server(server)),
        ], plain(split_flag(server.name)[1] or server.name))

    def _head_menu(self, sub_id: str) -> None:
        win = self._win
        if sub_id == MANUAL:
            win.menu([(T.section.menu_add_links, self._on_add_links)])
            return
        if not (sub := win.ctrl.store.subscription(sub_id)):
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
        self._search_timer.start(slint.TimerMode.SingleShot, _SEARCH_PAUSE, self._on_search_pause)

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
        """Повторный клик по той же колонке — исходный порядок подписки."""
        view = self._win.ctrl.set_view(sort="" if self._win.ctrl.store.view.sort == key else key)
        self._win.ui.Servers.sort = view.sort
        self.rebuild()

    def _on_toggle(self, key: str) -> None:
        ctrl = self._win.ctrl
        ctrl.set_collapsed(key, key not in ctrl.store.collapsed)
        self._draw()

    def _on_head_ping(self, key: str) -> None:
        servers = next((shown for plan, shown in self._sections if plan.key == key), [])
        if servers:
            self._win.ctrl.ping(servers)

    def _on_head_refresh(self, sub_id: str) -> None:
        self._win.ctrl.refresh(sub_id)

    def _on_head_menu(self, sub_id: str) -> None:
        self._head_menu(sub_id)

    def _on_connect(self, server_id: str) -> None:
        if server := self._servers.get(server_id):
            self._win.ctrl.connect(server)

    def _on_add(self, server_id: str) -> None:
        """Кнопка строки: добавить в выбранную группу или убрать, если сервер в ней отдельно; групп нет — новая."""
        if not (server := self._servers.get(server_id)):
            return
        ctrl = self._win.ctrl
        if not (g := ctrl.store.selected_group()):
            self._on_new_group(server)
        elif ctrl.store.member(g, server):
            ctrl.remove_from_group(g.id, server)
        else:
            ctrl.add_to_group(g.id, server)

    def _on_ping(self, server_id: str) -> None:
        if server := self._servers.get(server_id):
            self._win.ctrl.ping([server])

    def _on_copy(self, server_id: str) -> None:
        if server := self._servers.get(server_id):
            self._win.on_copy(server.raw)

    def _on_server_menu(self, server_id: str) -> None:
        if server := self._servers.get(server_id):
            self._server_menu(server)

    def _on_open(self, server: Server) -> None:
        self._win.ctrl.group_from(server.source, server)

    def _on_add_to(self, g: Group, server: Server) -> None:
        self._win.ctrl.add_to_group(g.id, server)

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

    def _on_delete_server(self, server: Server) -> None:
        self._win.ctrl.remove_manual_server(server.id)

    def _on_add_subscription(self) -> None:
        self._win.dialogs.subscription(self._on_save_new)

    def _on_save_new(self, sub: Subscription) -> None:
        self._win.ctrl.add_subscription(sub)

    def _on_edit(self, sub: Subscription) -> None:
        self._win.dialogs.subscription(self._on_save_edited, sub)

    def _on_save_edited(self, sub: Subscription) -> None:
        self._win.ctrl.update_subscription(sub)

    def _on_delete(self, sub: Subscription) -> None:
        self._win.confirm(T.subs.delete_title, T.subs.delete_ask.format(name=sub.name),
                          lambda: self._on_delete_confirmed(sub))

    def _on_delete_confirmed(self, sub: Subscription) -> None:
        self._win.ctrl.remove_subscription(sub.id)

    def _on_add_links(self) -> None:
        clip = self._win.read_clipboard()
        initial = clip if "://" in clip or clip.strip().startswith(("{", "[")) else ""
        self._win.dialogs.links(self._on_links, initial)

    def _on_links(self, text: str) -> int:
        return self._win.ctrl.add_manual(text)

    def _on_refresh_all(self) -> None:
        self._win.ctrl.refresh_all()

    def _on_ping_all(self) -> None:
        servers = {s.id: s for _, shown in self._sections for s in shown}  # по группам — с повторами
        self._win.ctrl.ping(list(servers.values()))
