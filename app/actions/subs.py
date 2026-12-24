"""Подписки и серверы, добавленные вручную."""
from __future__ import annotations

from common.events import Event
from common.parser.models import Server
from app.services.loader import Loader
from app.state.catalog import MANUAL
from app.state.models import Subscription, unique_name
from app.state.store import Store
from .changes import Changes


class Subscriptions:
    def __init__(self, store: Store, changes: Changes, loader: Loader) -> None:
        self._store = store
        self._changes = changes
        self._loader = loader

    def add(self, sub: Subscription) -> None:
        """Пустое имя заменяется доменом из URL; занятое получает номер: «a.example.ru (2)»."""
        cat = self._store.catalog
        if not sub.name:
            domain = sub.url.split("/")[2] if "://" in sub.url else sub.url
            sub.name = unique_name(domain, {s.name for s in cat.subscriptions})
        cat.subscriptions.append(sub)
        cat.set_servers(sub.id, [])
        self._changes.save()
        self._changes.post_event(Event.SUBS)
        self.refresh(sub.id)

    def update(self, sub: Subscription) -> None:
        """Заменить подписку с тем же id. Итог загрузки остаётся прежним: она могла закончиться, пока был открыт
        диалог."""
        cat = self._store.catalog
        if old := cat.subscription(sub.id):
            sub.updated, sub.info = old.updated, old.info
        cat.subscriptions = [sub if s.id == sub.id else s for s in cat.subscriptions]
        self._changes.save()
        self._changes.post_event(Event.SUBS)
        self._changes.post_event(Event.GROUPS)
        self.refresh(sub.id)

    def remove(self, sub_id: str) -> None:
        self._store.remove_subscription(sub_id)
        self._changes.post_event(Event.SUBS)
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

    def refresh_due(self) -> None:
        """Обновить подписки, которым пора (Loader.due), если это включено в настройках."""
        if self._store.settings.auto_refresh:
            for s in list(self._store.catalog.subscriptions):
                if self._loader.due(s):
                    self._loader.refresh(s, auto=True)

    def error(self, sub_id: str) -> str:
        """Почему не удалась последняя загрузка; пусто — удалась или её не было."""
        return self._loader.errors.get(sub_id, "")

    def add_servers(self, servers: list[Server]) -> None:
        """Серверы по ссылке, без подписки."""
        self._loader.add_servers(servers)

    def remove_manual_server(self, server_id: str) -> None:
        self._store.catalog.remove_manual(server_id)
        self._changes.post_event(Event.SUB, MANUAL)
        self._changes.groups()
