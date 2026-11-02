"""Загрузка подписок в фоне."""
from __future__ import annotations

import time
from dataclasses import dataclass
from email.message import Message
from typing import TYPE_CHECKING, Callable

from common.fetch import fetch
from common.parser.models import Server
from common.parser.parse import parse_text
from common.threads import ThreadPool
from app.state.models import Subscription
from app.state.store import Store

if TYPE_CHECKING:
    from app.controller import PostEvent


@dataclass
class _Answer:
    """Ответ панели. refusal — заголовок Remnawave, с которым панель вместо серверов отдаёт заглушки
    («Приложение не поддерживается»): x-hwid-not-supported (нет или не принят HWID),
    x-hwid-max-devices-reached (лимит устройств). Пусто — ответ настоящий."""
    servers: list[Server]
    errors: list[str]    # строки, которые не удалось разобрать
    refusal: str = ""


def _parse_answer(body: str, headers: Message) -> _Answer:
    refusal = next((h for h in ("x-hwid-max-devices-reached", "x-hwid-not-supported")
                    if headers.get(h, "").lower() == "true"), "")
    return _Answer(*parse_text(body), refusal)


def _refusal_text(refusal: str, sub: Subscription) -> str:
    if refusal == "x-hwid-max-devices-reached":
        return "достигнут лимит устройств — удалите лишнее устройство в панели провайдера"
    if sub.hwid:
        # Панель может кэшировать ответ, полученный без HWID, на десятки секунд.
        return "панель не приняла HWID — повторите обновление через минуту"
    return "панель требует HWID — задайте его в настройках подписки"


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
        self._post_event("busy", sub.id, True)
        self._pool.submit(self._download, sub)

    def _download(self, sub: Subscription) -> None:
        try:
            self._load_servers(sub)
        finally:
            self._loading.discard(sub.id)

    def _load_servers(self, sub: Subscription) -> None:
        try:
            answer = fetch(sub.url, _parse_answer, sub.headers)
        except OSError as e:
            self._post_event("busy", sub.id, False)
            self._post_event("error", f"{sub.name}: не удалось загрузить подписку: {e}")
            return
        self._post_event("busy", sub.id, False)
        if answer.refusal:
            # Список серверов не трогаем: заглушки заменили бы рабочие серверы групп.
            self._post_event("error", f"{sub.name}: {_refusal_text(answer.refusal, sub)} (серверы не обновлены)")
            return
        if not (current := self._store.catalog.subscription(sub.id)):
            return  # подписку удалили, пока шла загрузка
        current.updated = time.time()
        self._store.catalog.set_servers(sub.id, answer.servers)
        self._store.save()
        self._post_event("sub", sub.id)
        self._post_event("groups")
        if answer.errors:
            self._post_event("log", f"[{sub.name}] пропущено: " + "; ".join(answer.errors[:5]))
        if answer.servers:
            names = ", ".join(s.name for s in answer.servers[:3]) + (" …" if len(answer.servers) > 3 else "")
            self._post_event("info", f"{sub.name}: серверов {len(answer.servers)} — {names}")
        else:
            self._post_event("error", f"{sub.name}: в подписке не найдено серверов")
        self._on_loaded()

    def close(self) -> None:
        self._pool.close()
