"""Пинг серверов и выбор самого быстрого сервера группы."""
from __future__ import annotations

import contextlib
import ipaddress
import json
from typing import Callable

from common.events import Event
from common.fetch import fetch
from common.parser.models import Server
from common.texts import T
from engine.xray.probe import Pings, UrlCheck
from app.services.ports import Ports
from app.state.models import Group
from app.state.store import Store
from .changes import Changes

_COUNTRY = ("country_code", "countryCode", "country", "loc")  # loc — последним: у ipinfo.io это координаты


def _parse_ip(body: str, _headers: object) -> tuple[str, str]:
    """(IP, страна или «») из ответа Settings.ip_url: строки «ключ=значение» (Cloudflare), JSON или один IP;
    ValueError — ответ не тот."""
    try:
        info = json.loads(body)
    except ValueError:
        info = dict(line.split("=", 1) for line in body.splitlines() if "=" in line) or {"ip": body.strip()}
    try:
        ip = str(ipaddress.ip_address(info.get("ip") or info.get("query")))   # query — ip-api.com
    except (AttributeError, ValueError) as e:
        raise ValueError(T.groups.ip_bad_answer) from e
    return ip, next((str(info[k]) for k in _COUNTRY if info.get(k)), "")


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
        self._pings.check(servers, self._ports.xray, self._store.settings.probe_url, done, self._ports.serving())

    def check_url(self, url: str, groups: list[Group]) -> list[UrlCheck]:
        """«Проверить» у URL пробы в настройках: напрямую, затем через каждую группу; ждёт итог — не из потока GUI."""
        return self._pings.check_urls(url, [contextlib.nullcontext(0), *map(self._ports.open, groups)])

    def ping_all(self, servers: list[Server]) -> bool:
        """«Пинг все»; False — прежний ещё идёт, новый не запущен."""
        if self._all:
            return False
        self._all = True
        self.ping(servers, self._all_done)
        return True

    def _all_done(self, checked: bool) -> None:
        self._all = False

    def exit_ip(self, g: Group) -> None:
        """«Узнать IP»: адрес и страна, которые видят сайты через группу, — событие info или error."""
        self._pings.submit(self._exit_ip, g, self._store.settings.ip_url)

    def _exit_ip(self, g: Group, url: str) -> None:
        try:
            with self._ports.open(g) as port:
                ip, country = fetch(url, _parse_ip, timeout=10, port=port)
        except (OSError, ValueError) as e:
            self._changes.post_event(Event.ERROR, T.groups.ip_failed.format(name=g.name, error=e))
            return
        self._changes.post_event(Event.INFO, T.groups.ip_found.format(name=g.name, ip=ip, country=country or "—"))

    def ping_group(self, g: Group) -> None:
        self.ping(self._store.catalog.servers_of(g))

    def _best(self, servers: list[Server]) -> tuple[int, Server] | None:
        """Сервер с наименьшим пингом и его пинг, мс; None — ни один не ответил."""
        ms = self._pings.ms
        alive = [(delay, s) for s in servers if isinstance(delay := ms.get(s.id), int) and delay >= 0]
        return min(alive, key=lambda x: x[0], default=None)

    def spare(self, g: Group) -> tuple[int, Server] | None:
        """На какой сервер группы перейти с рабочего: самый быстрый по последнему пингу."""
        return self._best([s for s in self._store.catalog.servers_of(g) if s.id != g.working])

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
        if not (found := self._best(self._store.catalog.servers_of(g))):
            self._changes.post_event(Event.ERROR, T.groups.no_alive)
            return
        delay, best = found
        g.working = best.id
        self._changes.groups()
        self._changes.post_event(Event.INFO, T.groups.fastest.format(name=best.name, delay=T.units.ms.format(n=delay)))
