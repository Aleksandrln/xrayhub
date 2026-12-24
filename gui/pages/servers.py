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
from common.texts import T
from gui.kit.theme import MUTED, YELLOW, ping_text, plain, split_flag
from gui.kit.ui import SEARCH_PAUSE, Rows
from gui.present import ago, group_title, source_title, sub_usage
from .groups.shared import pin_items, undo_free

if TYPE_CHECKING:
    from gui.window import MainWindow

_META_TICK = timedelta(seconds=30)
_REFRESH_TICK = timedelta(minutes=1)  # проверка, не пора ли обновить подписки; первая — через минуту после запуска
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


def _country_title(cc: str, servers: list[Server]) -> str:
    """Название раздела страны: первое слово, общее у имён всех её серверов («Германия-1», «Германия-2»),
    иначе код страны."""
    if not cc:
        return T.view.no_country
    words = {m.group(0) if (m := _WORD.search(split_flag(s.name)[1])) else "" for s in servers}
    return words.pop() if len(words) == 1 and "" not in words else cc


def _grouped(by: str, servers: list[Server]) -> list[_Plan]:
    """Разделы группировки country, proto или none; серверы без страны — последними."""
    if not servers:
        return []
    if by not in ("country", "proto"):
        return [_Plan("none", "", servers, head=False)]
    buckets: dict[str, list[Server]] = {}
    for s in servers:
        buckets.setdefault(split_flag(s.name)[0] if by == "country" else _parts(s)[0], []).append(s)
    if by == "proto":
        return [_Plan(f"proto:{k}", k, buckets[k]) for k in sorted(buckets)]
    plans = [_Plan(f"country:{cc}", _country_title(cc, lst), lst, cc=cc) for cc, lst in buckets.items()]
    return sorted(plans, key=lambda p: (not p.cc, p.title.casefold()))


def _row(**fields: object) -> dict:
    """Строка модели ServerRow: все поля структуры, заданы — fields."""
    return {"kind": "row", "key": "", "flag": flag(""), "has_flag": False, "title": "", "count": "", "meta": "",
            "meta_tone": MUTED, "hint": "", "usage": "", "usage_tone": MUTED,
            "collapsed": False, "sub": False, "name": "", "proto": "", "source": "", "ping": "",
            "ping_tone": MUTED, "live": False, "mark": "", "mark_kind": "", **fields}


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
        self._target: Group | None = None  # цель клика — выбранная группа: её серверы помечены, рабочий выделен
        self._target_title = ""
        self._marks: dict[tuple[str, str], str] = {}  # (подписка, id сервера) выбранной группы → pinned / free
        view, g = win.ctrl.store.view, win.ui.Servers
        g.rows = self._rows
        g.grouping, g.alive, g.sort = view.grouping, view.alive, view.sort
        win.bind(g, search_edited=self._on_search, grouping_changed=self._on_grouping, alive_changed=self._on_alive,
                 sort_by=self._on_sort, add_sub=self._on_add_subscription,
                 refresh_all=self._on_refresh_all, ping_all=self._on_ping_all, toggle=self._on_toggle,
                 head_ping=self._on_head_ping, head_refresh=self._on_head_refresh, head_menu=self._on_head_menu,
                 connect=self._on_connect, to_group=self._on_to_group, ping=self._on_ping,
                 menu=self._on_server_menu)
        self._search_timer = slint.Timer()
        self._meta_timer = slint.Timer()
        self._meta_timer.start(slint.TimerMode.Repeated, _META_TICK, self._on_tick)
        self._due_timer = slint.Timer()
        self._due_timer.start(slint.TimerMode.Repeated, _REFRESH_TICK, self._on_due)

    # --- построение ---

    def _plans(self) -> list[_Plan]:
        """Разделы текущей группировки, без фильтров: число «показано из» считает раздел."""
        ctrl = self._win.ctrl
        catalog, by = ctrl.store.catalog, ctrl.store.view.grouping
        subs = [_Plan(sid, source_title(ctrl, sid), catalog.servers_in(sid), sub_id=sid) for sid in catalog.sources()]
        if by == "sub":
            return subs
        # Подписка без серверов в других группировках — своим разделом в конце: её обновление и меню.
        return _grouped(by, [s for p in subs for s in p.servers]) + [p for p in subs if not p.servers]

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
        self._sections = [(p, self._shown(p.servers)) for p in self._plans()]
        self._win.ui.Servers.empty = not self._win.ctrl.store.catalog.sources()
        self._draw()

    def rebuild_section(self, sub_id: str) -> None:
        """Серверы подписки обновились: в группировке по подписке пересчитывается только её раздел."""
        store = self._win.ctrl.store
        i = next((i for i, (p, _) in enumerate(self._sections) if p.sub_id == sub_id), -1)
        if store.view.grouping != "sub" or i < 0:
            self.rebuild()
            return
        plan = replace(self._sections[i][0], servers=store.catalog.servers_in(sub_id))
        self._sections[i] = (plan, self._shown(plan.servers))
        self._find_state()
        self._draw()

    def refresh_groups(self) -> None:
        """Кнопки добавления в выбранную группу и подсветка рабочих серверов."""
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
        return _row(kind="head", key=plan.key, title=plan.title, count=count, **self._meta(plan.sub_id),
                    collapsed=collapsed, sub=bool(plan.sub_id) and plan.sub_id != MANUAL,
                    flag=flag(plan.cc), has_flag=bool(plan.cc))

    def _meta(self, sub_id: str) -> dict:
        """Раздел подписки: трафик и срок; идёт загрузка, когда она была или что не удалась (причина — подсказкой)."""
        ctrl = self._win.ctrl
        if not (sub := ctrl.store.catalog.subscription(sub_id)):
            return {}
        usage, usage_tone = sub_usage(sub.info)
        error = ctrl.subs.error(sub_id)
        when = ago(time.time() - sub.updated)
        if sub_id in self._busy:
            meta = T.section.busy
        elif error:
            meta = T.section.stale.format(ago=when) if sub.updated else T.section.failed
        else:
            meta = T.section.updated.format(ago=when) if sub.updated else ""
        return {"meta": meta, "meta_tone": YELLOW if error and sub_id not in self._busy else MUTED,
                "hint": plain(error), "usage": usage, "usage_tone": usage_tone}

    def _server_row(self, s: Server) -> dict:
        cc, name = split_flag(s.name)
        ping, ping_tone = ping_text(self._win.ctrl.pings.ms.get(s.id, False))
        kind = self._marks.get((s.source, s.id), "")
        mark = self._target_title if kind else ""
        if kind == "free":
            mark = T.section.mark_free.format(group=mark)
        live = bool(kind) and self._target.working == s.id
        return _row(key=s.id, flag=flag(cc), name=name or s.name, proto=" / ".join(p for p in _parts(s) if p != "—"),
                    source=source_title(self._win.ctrl, s.source), ping=ping, ping_tone=ping_tone, live=live,
                    mark=mark, mark_kind=kind)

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

    def _find_state(self) -> None:
        """Серверы цели клика (выбранной группы): один проход на все строки."""
        self._target, self._marks = self._win.ctrl.store.selected_group(), {}
        if g := self._target:
            self._target_title = group_title(g)
            self._marks = {(r.sub_id, r.server_id): "pinned" for r in g.pinned}
            if g.free:
                self._marks[(g.free.sub_id, g.free.server_id)] = "free"

    def _server_menu(self, server: Server) -> None:
        """Меню сервера: правая кнопка по строке и «⋯»."""
        win = self._win
        manual = server.source == MANUAL
        win.menu([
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

    def _on_due(self) -> None:
        self._win.ctrl.subs.refresh_due()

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
        """Клик по серверу: свободный слот выбранной группы; заменённый свободный можно вернуть из тоста. Цели нет,
        а группы есть, или она заблокирована — подсказка."""
        if not (server := self._servers.get(server_id)):
            return
        store = self._win.ctrl.store
        if not (g := store.selected_group()) and store.groups:
            self._win.toast(T.section.no_target, YELLOW)
        elif g and g.locked:
            self._win.toast(T.section.locked.format(group=group_title(g)), YELLOW)
        elif change := self._win.ctrl.groups.connect(server):
            undo_free(self._win, change)

    def _on_to_group(self, server_id: str) -> None:
        if server := self._servers.get(server_id):
            self._win.menu(pin_items(self._win.ctrl, server, lambda g: self._on_to_free(g, server),
                                     lambda: self._on_new_group(server)), beside=True)

    def _on_ping(self, server_id: str) -> None:
        if server := self._servers.get(server_id):
            self._win.ctrl.probe.ping([server])

    def _on_server_menu(self, server_id: str) -> None:
        if server := self._servers.get(server_id):
            self._server_menu(server)

    def _on_to_free(self, g: Group, server: Server) -> None:
        """В свободный слот группы; заменённый свободный можно вернуть из тоста."""
        if change := self._win.ctrl.groups.to_free(g.id, server):
            undo_free(self._win, change)

    def _on_new_group(self, server: Server) -> None:
        """Группа с этим сервером в свободном слоте, со свободным портом, включённая."""
        self._win.ctrl.groups.new(server)

    def _on_delete_server(self, server: Server) -> None:
        self._win.ctrl.subs.remove_manual_server(server.id)

    def _on_add_subscription(self) -> None:
        self._win.dialogs.subscription(self._on_save_new, on_servers=self._win.ctrl.subs.add_servers)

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
