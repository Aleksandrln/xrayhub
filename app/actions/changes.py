"""Уведомление об изменении состояния: сохранить, сообщить GUI, привести ядро к новому состоянию."""
from __future__ import annotations

from typing import TYPE_CHECKING, Callable

from app.state.store import Store

if TYPE_CHECKING:
    from app.controller import Emit


class Changes:
    def __init__(self, store: Store, emit: Emit, sync: Callable[[], None]) -> None:
        self.emit = emit
        self._store = store
        self._sync = sync

    def groups(self) -> None:
        """Группы или порты изменились: сохранить, событие groups, синхронизация ядра."""
        self._store.save()
        self.emit("groups")
        self._sync()

    def rules(self) -> None:
        """Правила изменились: их приложения — в известные, автогруппы без правил удаляются, событие rules, затем
        как groups."""
        self._store.remember_apps()
        self._store.drop_empty_autos()
        self.emit("rules")
        self.groups()
