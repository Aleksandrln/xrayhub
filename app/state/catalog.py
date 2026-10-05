"""Подписки и их серверы; поиск сервера по ссылке группы."""
from __future__ import annotations

from dataclasses import dataclass, field

from common.parser.models import Server
from .models import Group, Ref, Subscription

MANUAL = "manual"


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

    def set_servers(self, sub_id: str, servers: list[Server]) -> None:
        for s in servers:
            s.source = sub_id
        self.servers[sub_id] = servers

    @staticmethod
    def ref(server: Server) -> Ref:
        return Ref(server.source, server.id, server.key, server.name)

    def _find(self, ref: Ref) -> Server | None:
        """Сервер ссылки: по id, по ключу (если он у одного сервера подписки), по имени."""
        lst = self.servers.get(ref.sub_id, [])
        if found := next((s for s in lst if s.id == ref.server_id), None):
            return found
        same = [s for s in lst if ref.key and s.key == ref.key]
        return same[0] if len(same) == 1 else next((s for s in lst if s.name == ref.name), None)

    def find(self, ref: Ref) -> Server | None:
        """Сервер ссылки; найденный не по id обновляет ссылку. Рабочий сервер группы — по id ссылки, поэтому
        ссылки групп обновляет locate."""
        found = self._find(ref)
        if found:
            ref.server_id, ref.key, ref.name = found.id, found.key, found.name
        return found

    def locate(self, g: Group) -> dict[str, Server]:
        """id ссылки → сервер для найденных ссылок группы; рабочий следует за своей ссылкой."""
        out = {}
        for r in g.refs:
            old = r.server_id
            if srv := self.find(r):
                out[srv.id] = srv
                if g.working == old:
                    g.working = srv.id
        return out

    def servers_of(self, g: Group) -> list[Server]:
        """Найденные серверы группы: закреплённые, затем свободный."""
        return list(self.locate(g).values())

    def resolve(self, g: Group) -> Server | None:
        """Рабочий сервер группы; None — не выбран или его больше нет в подписке."""
        return self.locate(g).get(g.working) if g.working else None

    def ref_of(self, g: Group, server: Server) -> Ref | None:
        """Ссылка группы на этот сервер."""
        self.locate(g)
        return next((r for r in g.refs if r.server_id == server.id and r.sub_id == server.source), None)
