"""Загрузка подписок в фоне."""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable

from common.events import Event
from common.fetch import fetch
from common.parser.models import Server
from common.parser.parse import parse_text
from common.texts import T
from common.threads import ThreadPool
from app.state.models import Subscription
from app.state.store import Store

if TYPE_CHECKING:
    from email.message import Message

    from app.controller import PostEvent


@dataclass
class _Answer:
    """Ответ панели. refusal — заголовок Remnawave, с которым панель вместо серверов отдаёт заглушки
    («Приложение не поддерживается»): x-hwid-not-supported (нет или не принят HWID),
    x-hwid-max-devices-reached (лимит устройств). Пусто — ответ настоящий."""
    servers: list[Server]
    errors: list[str]    # строки, которые не удалось разобрать
    insecure: list[str]  # серверы с allowInsecure без пина
    refusal: str = ""


def _parse_answer(body: str, headers: Message) -> _Answer:
    refusal = next((h for h in ("x-hwid-max-devices-reached", "x-hwid-not-supported")
                    if headers.get(h, "").lower() == "true"), "")
    return _Answer(*parse_text(body), refusal)


def _refusal_text(refusal: str, sub: Subscription) -> str:
    if refusal == "x-hwid-max-devices-reached":
        return T.subs.hwid_limit
    if sub.hwid:
        # Панель может кэшировать ответ, полученный без HWID, на десятки секунд.
        return T.subs.hwid_rejected
    return T.subs.hwid_required


class Loader:
    """До четырёх подписок одновременно. Серверы подписки заменяются в store, затем вызывается on_loaded."""

    def __init__(self, store: Store, post_event: PostEvent, on_loaded: Callable[[], None]) -> None:
        self._store = store
        self._post_event = post_event
        self._on_loaded = on_loaded
        self._pool = ThreadPool("net", 4, post_event)
        self._loading: set[str] = set()   # id подписок в загрузке

    @property
    def loading(self) -> bool:
        return bool(self._loading)

    def refresh(self, sub: Subscription) -> None:
        """Подписка, которая уже загружается, второй раз не ставится."""
        if sub.id in self._loading:
            return
        self._loading.add(sub.id)
        self._post_event(Event.BUSY, sub.id, True)
        self._pool.submit(self._download, sub)

    def _download(self, sub: Subscription) -> None:
        try:
            self._load_servers(sub)
        finally:
            self._loading.discard(sub.id)

    def _load_servers(self, sub: Subscription) -> None:
        try:
            answer = fetch(sub.url, _parse_answer, sub.headers)
        except (OSError, ValueError) as e:  # ValueError — недопустимый URL или заголовок
            self._post_event(Event.BUSY, sub.id, False)
            self._post_event(Event.ERROR, T.subs.load_failed.format(name=sub.name, error=e))
            return
        self._post_event(Event.BUSY, sub.id, False)
        if answer.refusal:
            # Список серверов не трогаем: заглушки заменили бы рабочие серверы групп.
            self._post_event(Event.ERROR, T.subs.refused.format(name=sub.name, reason=_refusal_text(answer.refusal, sub)))
            return
        if not (current := self._store.catalog.subscription(sub.id)):
            return  # подписку удалили, пока шла загрузка
        current.updated = time.time()
        self._store.set_servers(sub.id, answer.servers)
        self._store.save()
        self._post_event(Event.SUB, sub.id)
        self._post_event(Event.GROUPS)
        if answer.errors:
            self._post_event(Event.LOG, T.subs.skipped.format(name=sub.name, errors="; ".join(answer.errors[:5])))
        if answer.insecure:
            names = ", ".join(answer.insecure[:3]) + (" …" if len(answer.insecure) > 3 else "")
            self._post_event(Event.LOG, T.subs.insecure.format(name=sub.name, n=len(answer.insecure), names=names))
        if answer.servers:
            names = ", ".join(s.name for s in answer.servers[:3]) + (" …" if len(answer.servers) > 3 else "")
            self._post_event(Event.INFO, T.subs.loaded.format(name=sub.name, n=len(answer.servers), names=names))
        else:
            self._post_event(Event.ERROR, T.subs.no_servers.format(name=sub.name))
        self._on_loaded()

    def close(self) -> None:
        self._pool.close()
