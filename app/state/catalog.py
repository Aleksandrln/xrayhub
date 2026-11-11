"""Подписки и их серверы; поиск сервера по ссылке группы."""
from __future__ import annotations

from dataclasses import dataclass, field

from common.parser.models import Server
from .models import Group, Ref, Subscription

MANUAL = "manual"


def _match(pool: list[Server], key: str, name: str) -> Server | None:
    """Сервер из pool по ключу, если он у одного сервера, иначе по имени."""
    same = [s for s in pool if key and s.key == key]
    return same[0] if len(same) == 1 else next((s for s in pool if s.name == name), None)


@dataclass
class Catalog:
    subscriptions: list[Subscription] = field(default_factory=list)
    servers: dict[str, list[Server]] = field(default_factory=lambda: {MANUAL: []})  # sub_id → серверы

    def sources(self) -> list[str]:
        """sub_id источников серверов в порядке отображения; MANUAL — в конце, если не пусто."""
        out = [s.id for s in self.subscriptions]
        if self.servers.get(MANUAL):
            out.append(MANUAL)
        return out

    def subscription(self, sub_id: str) -> Subscription | None:
        return next((s for s in self.subscriptions if s.id == sub_id), None)

    def with_url(self, url: str) -> Subscription | None:
        return next((s for s in self.subscriptions if s.url == url), None)

    def set_servers(self, sub_id: str, servers: list[Server]) -> None:
        """Новый список серверов источника. Сервер прежнего списка сохраняет id: совпала ссылка, иначе ключ
        (если он у одного сервера), иначе имя. Поэтому ссылки групп после обновления подписки не устаревают."""
        pool, rest = list(self.servers.get(sub_id, [])), []
        for s in servers:
            s.source = sub_id
            if old := next((o for o in pool if o.raw == s.raw), None):
                s.id = old.id
                pool.remove(old)
            else:
                rest.append(s)
        for s in rest:
            if old := _match(pool, s.key, s.name):
                s.id = old.id
                pool.remove(old)
        self.servers[sub_id] = servers

    def relink(self, g: Group) -> None:
        """Ссылки группы — на серверы загруженных источников: по id, иначе по ключу и имени (группы из архива).
        Ключ и имя ссылки — как у сервера, рабочий — за ссылкой."""
        for r in g.refs:
            if srv := self.find(r) or self._guess(g, r):
                if g.working == r.server_id:
                    g.working = srv.id
                r.server_id, r.key, r.name = srv.id, srv.key, srv.name

    def _guess(self, g: Group, r: Ref) -> Server | None:
        """Сервер ссылки по ключу и имени среди серверов её источника, на которые не ссылается группа."""
        taken = {x.server_id for x in g.refs if x.sub_id == r.sub_id}
        return _match([s for s in self.servers.get(r.sub_id, []) if s.id not in taken], r.key, r.name)

    @staticmethod
    def ref(server: Server) -> Ref:
        return Ref(server.source, server.id, server.key, server.name)

    def find(self, ref: Ref) -> Server | None:
        return next((s for s in self.servers.get(ref.sub_id, []) if s.id == ref.server_id), None)

    def found(self, g: Group) -> dict[str, Server]:
        """id ссылки → сервер для ссылок группы, сервер которых есть."""
        return {r.server_id: s for r in g.refs if (s := self.find(r))}

    def servers_of(self, g: Group) -> list[Server]:
        """Найденные серверы группы: закреплённые, затем свободный."""
        return list(self.found(g).values())

    def resolve(self, g: Group) -> Server | None:
        """Рабочий сервер группы; None — не выбран или его больше нет в подписке."""
        return next((s for r in g.refs if r.server_id == g.working and (s := self.find(r))), None)

    def ref_of(self, g: Group, server: Server) -> Ref | None:
        """Ссылка группы на этот сервер."""
        return next((r for r in g.refs if r.server_id == server.id and r.sub_id == server.source), None)
