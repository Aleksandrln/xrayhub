"""Подписки и серверы, добавленные вручную."""
from __future__ import annotations

from app.services.loader import Loader
from app.state.catalog import MANUAL
from app.state.models import Subscription
from app.state.store import Store
from .changes import Changes


def _unique_name(url: str, taken: set[str]) -> str:
    """Домен из URL; занятое имя получает номер: «a.example.ru (2)»."""
    name = url.split("/")[2] if "://" in url else url
    base, i = name, 2
    while name in taken:
        name, i = f"{base} ({i})", i + 1
    return name


class Subscriptions:
    def __init__(self, store: Store, changes: Changes, loader: Loader) -> None:
        self._store = store
        self._changes = changes
        self._loader = loader

    def add(self, sub: Subscription) -> None:
        """Пустое имя заменяется доменом из URL."""
        cat = self._store.catalog
        if not sub.name:
            sub.name = _unique_name(sub.url, {s.name for s in cat.subscriptions})
        cat.subscriptions.append(sub)
        cat.servers[sub.id] = []
        self._changes.save()
        self._changes.post_event("subs")
        self.refresh(sub.id)

    def update(self, sub: Subscription) -> None:
        """Заменить подписку с тем же id. Время загрузки остаётся прежним: загрузка могла закончиться,
        пока был открыт диалог."""
        cat = self._store.catalog
        if old := cat.subscription(sub.id):
            sub.updated = old.updated
        cat.subscriptions = [sub if s.id == sub.id else s for s in cat.subscriptions]
        self._changes.save()
        self._changes.post_event("subs")
        self._changes.post_event("groups")
        self.refresh(sub.id)

    def remove(self, sub_id: str) -> None:
        self._store.remove_subscription(sub_id)
        self._changes.post_event("subs")
        self._changes.groups()

    def refresh(self, sub_id: str) -> None:
        if sub := self._store.catalog.subscription(sub_id):
            self._loader.refresh(sub)

    def refresh_all(self) -> bool:
        """False — какая-то подписка ещё загружается, новое обновление не запущено."""
        if self._loader.loading:
            return False
        for s in self._store.catalog.subscriptions:
            self.refresh(s.id)
        return True

    def remove_manual_server(self, server_id: str) -> None:
        servers = self._store.catalog.servers
        servers[MANUAL] = [s for s in servers[MANUAL] if s.id != server_id]
        self._changes.post_event("sub", MANUAL)
        self._changes.groups()
