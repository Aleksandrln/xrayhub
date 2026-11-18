"""Сохранение настроек в архив и загрузка из него (app/state/archive.py)."""
from __future__ import annotations

from collections.abc import Callable
from typing import NamedTuple

from common.events import Event
from app.state import archive
from app.state.models import Settings
from app.state.store import Store
from .changes import Changes
from .groups import free_port
from .subs import Subscriptions


class Restored(NamedTuple):
    parts: list[str]  # загруженные части, в порядке archive.PARTS
    missing: int      # ссылок загруженных групп без сервера (archive.put_groups)


class Backup:
    def __init__(self, store: Store, changes: Changes, subs: Subscriptions,
                 update_settings: Callable[[Settings], None]) -> None:
        self._store = store
        self._changes = changes
        self._subs = subs
        self._update_settings = update_settings

    def snapshot(self, parts: set[str], servers: bool) -> dict[str, bytes]:
        """Файлы архива (archive.dump); запись — archive.write в фоне."""
        return archive.dump(self._store, parts, servers)

    def restore(self, found: archive.Archive, parts: set[str], servers: bool, replace_subs: bool,
                replace_groups: bool) -> Restored:
        """Части parts, которые есть в архиве: настройки, затем подписки (replace_subs — вместо текущих, иначе
        добавить новые), затем группы и правила (replace_groups — вместо текущих, иначе добавить). Подписки без
        серверов загружаются."""
        store, done = self._store, [p for p in archive.PARTS if p in parts & found.parts]
        if archive.SETTINGS in done:
            self._update_settings(archive.settings(store, found))
        load = archive.put_subscriptions(store, found, servers, replace_subs) if archive.SUBS in done else []
        missing = (archive.put_groups(store, found, replace_groups, lambda: free_port(store))
                   if archive.GROUPS in done else 0)
        if archive.SUBS in done or archive.GROUPS in done:
            self._changes.post_event(Event.SUBS)
            self._changes.rules()
        for sub_id in load:
            self._subs.refresh(sub_id)
        return Restored(done, missing)
