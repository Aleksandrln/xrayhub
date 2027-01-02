"""Группы: серверы, рабочий сервер, порт, выбор группы. Серверы и рабочий заблокированной группы (Group.locked)
не меняются; исключения — свободный слот из меню стрелки строки сервера (Groups.to_free) и новый закреплённый
(Groups.add_pinned), рабочий и тогда тот же."""
from __future__ import annotations

from dataclasses import dataclass

from common import loopback
from common.events import Event
from common.parser.models import Server
from common.texts import T
from app.state.models import OTHERS, Group, Ref
from app.state.store import Store
from .changes import Changes

_MIN_PORT = 1024


@dataclass(frozen=True)
class FreeChange:
    """Свободный сервер группы заменён: прежнее состояние для «Вернуть»."""
    group_id: str
    free: Ref | None
    working: str
    enabled: bool
    old_name: str
    new_name: str


def free_port(store: Store) -> int:
    """Следующий за наибольшим портом групп (не меньше settings.first_port), не занятый другими программами."""
    port = max([store.settings.first_port - 1] + [g.port for g in store.groups]) + 1
    while not loopback.port_free(port):
        port += 1
    return port


def server_group(store: Store, server: Server, name: str = "", auto_port: bool = False) -> Group:
    """Новая группа первой в списке: сервер в свободном слоте, включена; name "" — имя сервера. auto_port —
    под приложения: без порта и удалится без правил (Group.auto_port); иначе со свободным портом."""
    g = Group(store.groups.unique_name(name.strip() or server.name), free=store.catalog.ref(server),
              working=server.id, port=0 if auto_port else free_port(store), enabled=True, auto_port=auto_port)
    store.groups.insert(0, g)
    return g


class Groups:
    def __init__(self, store: Store, changes: Changes) -> None:
        self._store = store
        self._changes = changes

    def _open(self, group_id: str) -> Group | None:
        """Группа, серверы которой можно менять: не заблокирована."""
        g = self._store.groups.get(group_id)
        return g if g and not g.locked else None

    def add(self, name: str) -> Group:
        """Пустая группа со свободным портом, первой в списке; она становится выбранной."""
        g = Group(self._store.groups.unique_name(name.strip() or T.groups.blank_name), port=free_port(self._store))
        self._store.groups.insert(0, g)
        self._store.selected = g.id
        self._changes.groups()
        return g

    def new(self, server: Server, name: str = "", auto_port: bool = False) -> Group:
        """Группа сервера (server_group), она становится выбранной."""
        g = server_group(self._store, server, name, auto_port)
        self._store.selected = g.id
        self._changes.groups()
        return g

    def connect(self, server: Server) -> FreeChange | None:
        """Клик по серверу в общем списке: set_free для выбранной группы. Групп нет — новая группа, есть, но ни одна
        не выбрана или выбранная заблокирована — ничего. FreeChange — замена прежнего
        свободного, её можно отменить (revert_free)."""
        g = self._store.selected_group()
        if not g:
            if not self._store.groups:
                self.new(server)
            return None
        return self.set_free(g.id, server)

    def set_free(self, group_id: str, server: Server) -> FreeChange | None:
        """Сервер группы становится рабочим. Остальные встают в свободный слот вместо прежнего и становятся рабочим,
        если рабочий — не закреплённый: закреплённый рабочий не переключается и включение группы не меняется. Группа
        становится выбранной, в остальных случаях включается."""
        if not (g := self._open(group_id)):
            return None
        self._store.selected = g.id
        return self._put_free(g, server)

    def to_free(self, group_id: str, server: Server) -> FreeChange | None:
        """Стрелка строки сервера: сервер — в свободный слот группы, как set_free, но выбор групп не меняется; сервер
        уже в группе — ничего. Заблокированная: рабочий не переключается — рабочий свободный сначала закрепляется,
        у группы без рабочего он — новый; «Вернуть» нет."""
        g = self._store.groups.get(group_id)
        if not g or self._store.catalog.ref_of(g, server):
            return None
        if not g.locked:
            return self._put_free(g, server)
        if g.free and g.working == g.free.server_id:
            g.pinned.append(g.free)
        g.free = self._store.catalog.ref(server)
        g.working = g.working or server.id
        self._changes.groups()
        return None

    def _put_free(self, g: Group, server: Server) -> FreeChange | None:
        change, keep = None, False
        if ref := self._store.catalog.ref_of(g, server):
            g.working = ref.server_id
        else:
            if g.free:
                change = FreeChange(g.id, g.free, g.working, g.enabled, g.free.name, server.name)
            g.free = self._store.catalog.ref(server)
            keep = g.ref(g.working) in g.pinned
            if not keep:
                g.working = server.id
        if not keep:
            g.enabled = True
        self._changes.groups()
        return change

    def revert_free(self, change: FreeChange) -> None:
        """«Вернуть»: прежние свободный, рабочий сервер и включение."""
        if g := self._open(change.group_id):
            g.free, g.working, g.enabled = change.free, change.working, change.enabled
            self._changes.groups()

    def pick(self, group_id: str, server_id: str) -> None:
        """Клик по серверу в карточке: он рабочий, группа включается."""
        g = self._open(group_id)
        if g and g.ref(server_id):
            g.working = server_id
            g.enabled = True
            self._changes.groups()

    def put_back(self, group_id: str, server: Server) -> None:
        """Сервер, с которого группа ушла, снова рабочий; в ней его уже нет — встаёт в свободный слот."""
        if g := self._open(group_id):
            if not self._store.catalog.ref_of(g, server):
                g.free = self._store.catalog.ref(server)
            g.working, g.enabled = server.id, True
            self._changes.groups()

    def pin(self, group_id: str) -> None:
        """Свободный — в конец закреплённых, слот пустеет, рабочий не меняется."""
        g = self._open(group_id)
        if g and g.free:
            g.pinned.append(g.free)
            g.free = None
            self._changes.groups()

    def unpin(self, group_id: str, server_id: str) -> None:
        """Открепить: сервер — в свободный слот, прежний свободный — на его место в закреплённых; рабочий
        не меняется, из группы ничего не уходит."""
        g = self._open(group_id)
        if not g or (ref := g.ref(server_id)) not in g.pinned:
            return
        i = g.pinned.index(ref)
        if g.free:
            g.pinned[i] = g.free
        else:
            del g.pinned[i]
        g.free = ref
        self._changes.groups()

    def remove_server(self, group_id: str, server_id: str) -> None:
        """«Убрать из группы»: ушёл рабочий — рабочим становится первый закреплённый, иначе свободный."""
        g = self._open(group_id)
        if g and (ref := g.ref(server_id)):
            g.drop(ref)
            self._changes.groups()

    def add_pinned(self, group_id: str, server: Server) -> None:
        """«Добавить сервер», «Копировать в группу»: в конец закреплённых (свободный закрепляется); у группы без
        рабочего — рабочий. Заблокированная — тоже: рабочий у неё есть — не меняется, свободный не закрепляется."""
        if not (g := self._store.groups.get(group_id)):
            return
        if ref := self._store.catalog.ref_of(g, server):
            if ref is g.free and not g.locked:
                self.pin(group_id)
            return
        g.pinned.append(self._store.catalog.ref(server))
        g.working = g.working or server.id
        self._changes.groups()

    def rename(self, group_id: str, name: str) -> str:
        """Имя группы. '' или текст ошибки: пустое имя и имя другой группы не принимаются."""
        g = self._store.groups.get(group_id)
        name = name.strip()
        if not g:
            return ""
        if not name:
            return T.groups.name_empty
        if any(x.name == name for x in self._store.groups if x is not g):
            return T.groups.name_taken.format(name=name)
        g.name = name
        self._changes.groups()
        return ""

    def set_locked(self, group_id: str, on: bool) -> None:
        """Замок карточки: серверы и рабочий сервер группы не меняются."""
        if g := self._store.groups.get(group_id):
            g.locked = on
            self._changes.groups()

    def select(self, group_id: str) -> None:
        """Группа, в которую клик по серверу ставит его свободным; '' — снять выбор."""
        if not group_id or self._store.groups.get(group_id):
            self._store.selected = group_id
            self._changes.save()

    def swap(self, group_id: str, other_id: str) -> None:
        """«Выше» и «Ниже» в меню группы: other — соседняя (GroupList.near)."""
        g, other = self._store.groups.get(group_id), self._store.groups.get(other_id)
        if g and other:
            self._store.groups.swap(g, other)
            self._changes.groups()

    def remove(self, group_id: str) -> None:
        """Приложения группы переходят в «Все остальные»: их правила удаляются; «Все остальные» через группу
        получают Settings.on_port_down. Вместо выбранной выбирается первая оставшаяся группа."""
        s = self._store
        if g := s.groups.get(group_id):
            rules = s.rules.of(g)
            for r in rules:
                if r.id == OTHERS:
                    r.action, r.group_id = s.settings.on_port_down, ""
            s.rules.delete({r.id for r in rules})
            s.remove_group(group_id)
            if s.selected == group_id:
                s.selected = next((x.id for x in s.groups), "")
            self._changes.post_event(Event.RULES)
            self._changes.groups()

    def set_enabled(self, group_id: str, on: bool) -> None:
        """Кнопка питания — только группа (power), как set_all: Rule.enabled не меняется, правила выключенной
        группы пропускаются (Store.rule_on)."""
        if g := self._store.groups.get(group_id):
            self.power(g, on)
            self._changes.groups()

    def power(self, g: Group, on: bool) -> bool:
        """Только группа, без правил и без сохранения; False — не включилась: нет рабочего сервера."""
        if on and self._store.catalog.resolve(g) is None:
            g.enabled = False
            return False
        g.enabled = on
        return True

    def _put_port(self, g: Group, port: int, auto_port: bool) -> str:
        """'' или текст ошибки: порт вне диапазона или у другой группы."""
        if not _MIN_PORT <= port <= loopback.MAX_PORT:
            return T.groups.port_range.format(min=_MIN_PORT)
        if other := next((x for x in self._store.groups if x.port == port and x is not g), None):
            return T.groups.port_owned.format(port=port, group=other.name)
        g.port, g.auto_port = port, auto_port
        self._changes.groups()
        return ""

    def set_port(self, group_id: str, port: int) -> str:
        """Порт группы из её карточки; включённая группа переходит на него. Заданный порт снимает auto_port: группа
        остаётся и без правил. '' или текст ошибки."""
        g = self._store.groups.get(group_id)
        return self._put_port(g, port, auto_port=False) if g else ""

    def open_port(self, group_id: str) -> int:
        """«Включить локальный прокси»: группе без порта — свободный (set_port); 0 — не назначен."""
        g = self._store.groups.get(group_id)
        if not g or g.port or self.set_port(group_id, free_port(self._store)):
            return 0
        return g.port

    def release_port(self, group_id: str) -> int:
        """«Освободить порт»: группа работает без порта — для правил приложений. Прежний порт; 0 — его не было."""
        g = self._store.groups.get(group_id)
        if not g or not g.port:
            return 0
        port, g.port = g.port, 0
        self._changes.groups()
        return port

    def revert_port(self, group_id: str, port: int) -> str:
        """«Вернуть» после release_port; auto_port не меняется. '' или текст ошибки: порт уже у другой группы."""
        g = self._store.groups.get(group_id)
        return self._put_port(g, port, g.auto_port) if g and not g.port else ""

    def set_all(self, on: bool) -> None:
        """Выключить все, запомнив включённые (Group.resume), или включить запомненные; запомненных нет — все.
        Включаются только группы с сервером."""
        groups = self._store.groups
        if on:
            ready = [g for g in groups if self._store.catalog.resolve(g) is not None]
            for g in [g for g in ready if g.resume] or ready:
                g.enabled = True
            for g in groups:
                g.resume = False
        else:
            if any(g.enabled for g in groups):  # повторное «выключить» не стирает запомненное
                for g in groups:
                    g.resume = g.enabled
            for g in groups:
                g.enabled = False
        self._changes.groups()
