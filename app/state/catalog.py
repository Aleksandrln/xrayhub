"""Подписки и их серверы; поиск сервера по ссылке группы."""
from __future__ import annotations

import threading
from collections.abc import Collection

from common.parser.models import Server
from .models import Group, Ref, Subscription

MANUAL = "manual"


def _match(pool: list[Server], key: str, name: str) -> Server | None:
    """Сервер из pool по ключу, если он у одного сервера, иначе по имени."""
    same = [s for s in pool if key and s.key == key]
    return same[0] if len(same) == 1 else next((s for s in pool if s.name == name), None)


class Catalog:
    """Серверы меняются только методами каталога. Словарь серверов источника при изменении заменяется целиком:
    чтение — без блокировки, из любого потока. Изменения из GUI и фоновых потоков — по одному, под _lock."""

    def __init__(self, subscriptions: list[Subscription] | None = None,
                 servers: dict[str, list[Server]] | None = None) -> None:
        self.subscriptions = subscriptions or []
        self._servers: dict[str, dict[str, Server]] = {MANUAL: {}}  # sub_id → id → сервер, в порядке подписки
        for sub_id, lst in (servers or {}).items():
            self._servers[sub_id] = {s.id: s for s in lst}
        self._lock = threading.Lock()

    def sources(self) -> list[str]:
        """sub_id источников серверов в порядке отображения; MANUAL — в конце, если не пусто."""
        out = [s.id for s in self.subscriptions]
        if self._servers.get(MANUAL):
            out.append(MANUAL)
        return out

    def servers_in(self, sub_id: str, gone: bool = False) -> list[Server]:
        """Серверы источника по порядку; пусто — нет или ещё не загружены. gone — вместе с пропавшими из подписки."""
        return [s for s in list(self._servers.get(sub_id, {}).values()) if gone or not s.gone]

    def server_lists(self) -> dict[str, list[Server]]:
        """Серверы всех источников, с пропавшими из подписки, для записи в файл."""
        return {k: list(v.values()) for k, v in list(self._servers.items())}

    def subscription(self, sub_id: str) -> Subscription | None:
        return next((s for s in self.subscriptions if s.id == sub_id), None)

    def with_url(self, url: str) -> Subscription | None:
        return next((s for s in self.subscriptions if s.url == url), None)

    def set_servers(self, sub_id: str, servers: list[Server], keep: Collection[str] = ()) -> list[Server]:
        """Новый список серверов источника. Сервер прежнего списка сохраняет id: совпала ссылка, иначе ключ
        (если он у одного сервера), иначе имя. Поэтому ссылки групп после обновления подписки не устаревают.
        Пропавший сервер с id из keep остаётся с пометкой gone. Возвращает помеченные сейчас."""
        with self._lock:
            pool, rest = self.servers_in(sub_id, gone=True), []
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
            kept = [s for s in pool if s.id in keep]
            marked = [s for s in kept if not s.gone]
            for s in marked:
                s.gone = True
            self._servers[sub_id] = {s.id: s for s in servers + kept}
            return marked

    def add_manual(self, servers: list[Server]) -> None:
        """Дописать в MANUAL; ссылка, которая там уже есть, пропускается."""
        with self._lock:
            old = self._servers.get(MANUAL, {})
            have = {s.raw for s in old.values()}
            new = [s for s in servers if s.raw not in have]
            for s in new:
                s.source = MANUAL
            self._servers[MANUAL] = old | {s.id: s for s in new}

    def remove_manual(self, server_id: str) -> None:
        with self._lock:
            self._servers[MANUAL] = {k: s for k, s in self._servers.get(MANUAL, {}).items() if k != server_id}

    def remove_servers(self, sub_id: str) -> None:
        with self._lock:
            self._servers.pop(sub_id, None)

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
        return _match([s for s in self.servers_in(r.sub_id) if s.id not in taken], r.key, r.name)

    @staticmethod
    def ref(server: Server) -> Ref:
        return Ref(server.source, server.id, server.key, server.name)

    def find(self, ref: Ref) -> Server | None:
        return self._servers.get(ref.sub_id, {}).get(ref.server_id)

    def found(self, g: Group) -> dict[str, Server]:
        """id ссылки → сервер для ссылок группы, сервер которых есть."""
        return {r.server_id: s for r in g.refs if (s := self.find(r))}

    def servers_of(self, g: Group) -> list[Server]:
        """Найденные серверы группы: закреплённые, затем свободный."""
        return list(self.found(g).values())

    def resolve(self, g: Group) -> Server | None:
        """Рабочий сервер группы; None — не выбран или его больше нет в подписке."""
        return self.find(r) if (r := g.ref(g.working)) else None

    def ref_of(self, g: Group, server: Server) -> Ref | None:
        """Ссылка группы на этот сервер."""
        return next((r for r in g.refs if r.server_id == server.id and r.sub_id == server.source), None)
