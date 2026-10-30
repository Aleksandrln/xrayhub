"""Пинг серверов и выбор самого быстрого сервера группы."""
from __future__ import annotations

from common.parser.models import Server
from engine import exes
from engine.xray.probe import Pings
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

    def _xray_ok(self) -> bool:
        """Без xray пинговать нечем: событие error."""
        ok, msg = exes.check_xray(self._store.settings.xray_path)
        if not ok:
            self._changes.post_event("error", msg)
        return ok

    def ping(self, servers: list[Server]) -> None:
        if self._xray_ok():
            s = self._store.settings
            self._pings.check(servers, s.xray_path, s.probe_url)

    def ping_group(self, g: Group, servers: list[Server] | None = None) -> None:
        """Серверы группы (по умолчанию все): рабочий — через её поднятый порт, остальные — временным xray."""
        srv = self._store.catalog.resolve(g)
        rest = self._store.catalog.servers_of(g) if servers is None else servers
        if srv and self._ports.group_up(g) and any(s.id == srv.id for s in rest):
            self._pings.check_port(srv.id, g.port, self._store.settings.probe_url)
            rest = [s for s in rest if s.id != srv.id]
        if rest:
            self.ping(rest)

    def fastest(self, group_id: str) -> None:
        """«Выбрать самый быстрый»: пинг всех серверов группы, по его окончании — событие fastest
        (GUI вызывает choose_fastest в своём потоке)."""
        if (g := self._store.groups.get(group_id)) and self._xray_ok():
            s = self._store.settings
            self._pings.check(self._store.catalog.servers_of(g), s.xray_path, s.probe_url,
                              lambda: self._changes.post_event("fastest", group_id))

    def choose_fastest(self, group_id: str) -> None:
        """Рабочим становится сервер группы с наименьшим пингом среди ответивших; таких нет — рабочий прежний."""
        if not (g := self._store.groups.get(group_id)):
            return
        ms = self._pings.ms
        alive = [(delay, s) for s in self._store.catalog.servers_of(g)
                 if isinstance(delay := ms.get(s.id), int) and delay >= 0]
        if not alive:
            self._changes.post_event("error", "Нет доступных серверов")
            return
        delay, best = min(alive, key=lambda x: x[0])
        g.working = best.id
        self._changes.groups()
        self._changes.post_event("info", f"Рабочий: {best.name} · {delay} мс")
