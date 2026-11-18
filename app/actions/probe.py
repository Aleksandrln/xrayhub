"""Пинг серверов и выбор самого быстрого сервера группы."""
from __future__ import annotations

from typing import Callable

from common.events import Event
from common.parser.models import Server
from common.texts import T
from engine.xray.probe import Pings, UrlCheck
from app.services.ports import Ports
from app.state.models import Group
from app.state.store import Store
from .changes import Changes


class Probe:
    def __init__(self, store: Store, changes: Changes, pings: Pings, ports: Ports) -> None:
        self._store = store
        self._changes = changes
        self._pings = pings
        self._ports = ports
        self._all = False   # идёт «Пинг все»

    def ping(self, servers: list[Server], done: Callable[[bool], None] | None = None) -> None:
        """Запрос через каждый сервер: работающий на порту ядра — через этот порт, остальные — временным xray.
        Не блокирует; done(checked) — в потоке пула после всех (Pings.check)."""
        s = self._store.settings
        self._pings.check(servers, s.xray_path, s.probe_url, done, self._ports.serving())

    def check_url(self, url: str, ports: list[int]) -> list[UrlCheck]:
        """«Проверить» у URL пробы в настройках: напрямую, затем через каждый порт; ждёт итог — не из потока GUI."""
        return self._pings.check_urls(url, [0, *ports])

    def ping_all(self, servers: list[Server]) -> bool:
        """«Пинг все»; False — прежний ещё идёт, новый не запущен."""
        if self._all:
            return False
        self._all = True
        self.ping(servers, self._all_done)
        return True

    def _all_done(self, checked: bool) -> None:
        self._all = False

    def ping_group(self, g: Group) -> None:
        self.ping(self._store.catalog.servers_of(g))

    def fastest(self, group_id: str) -> None:
        """«Выбрать самый быстрый»: пинг всех серверов группы, по его окончании — событие fastest
        (GUI вызывает choose_fastest в своём потоке)."""
        if g := self._store.groups.get(group_id):
            self.ping(self._store.catalog.servers_of(g), lambda checked: self._fastest_done(group_id, checked))

    def _fastest_done(self, group_id: str, checked: bool) -> None:
        """Проверены не все — рабочий не меняется: выбор шёл бы по прежним значениям."""
        if checked:
            self._changes.post_event(Event.FASTEST, group_id)

    def choose_fastest(self, group_id: str) -> None:
        """Рабочим становится сервер группы с наименьшим пингом среди ответивших; таких нет — рабочий прежний.
        Заблокированная за время пинга группа не меняется."""
        if not (g := self._store.groups.get(group_id)) or g.locked:
            return
        ms = self._pings.ms
        alive = [(delay, s) for s in self._store.catalog.servers_of(g)
                 if isinstance(delay := ms.get(s.id), int) and delay >= 0]
        if not alive:
            self._changes.post_event(Event.ERROR, T.groups.no_alive)
            return
        delay, best = min(alive, key=lambda x: x[0])
        g.working = best.id
        self._changes.groups()
        self._changes.post_event(Event.INFO, T.groups.fastest.format(name=best.name, delay=T.units.ms.format(n=delay)))
