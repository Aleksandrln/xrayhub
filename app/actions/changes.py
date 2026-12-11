"""Уведомление об изменении состояния: сохранить, сообщить GUI, привести ядро к новому состоянию."""
from __future__ import annotations

from typing import TYPE_CHECKING, Callable

from common.events import Event
from common.texts import T
from app.state.store import Store

if TYPE_CHECKING:
    from app.controller import PostEvent


class Changes:
    def __init__(self, store: Store, post_event: PostEvent, sync: Callable[[], None],
                 save: Callable[[], None]) -> None:
        """save — отложенная запись state.json (Controller._save_soon)."""
        self.post_event = post_event
        self.save = save
        self._store = store
        self._sync = sync

    def groups(self) -> None:
        """Группы или порты изменились: сохранить, событие groups, синхронизация ядра."""
        self.save()
        self.post_event(Event.GROUPS)
        self._sync()

    def report_mixed(self) -> None:
        """Правила прежнего формата, ставшие выключенными (Store.mixed): прежние приложения — в имя, тост и строка
        «Лога» — один раз, state.json сохраняется уже в новом виде."""
        if mixed := self._store.mixed:
            self._store.mixed = []
            for r, apps in mixed:
                r.name = (T.rules.mixed_name.format(name=r.name, apps=apps) if r.name
                          else T.rules.mixed_apps.format(apps=apps))
            self.save()
            text = T.rules.mixed_report.format(n=len(mixed), names="; ".join(r.name for r, _ in mixed))
            self.post_event(Event.INFO, text)
            self.post_event(Event.LOG, text)

    def rules(self) -> None:
        """Правила изменились: их приложения — в известные, группы с auto_port без правил удаляются (drop_unused),
        событие rules, затем как groups."""
        self.report_mixed()
        self._store.remember_apps()
        self._store.drop_unused()
        self.post_event(Event.RULES)
        self.groups()
