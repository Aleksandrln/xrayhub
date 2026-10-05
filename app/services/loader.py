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
    from app.controller import Emit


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

    def __init__(self, store: Store, emit: Emit, on_loaded: Callable[[], None]) -> None:
        self._store = store
        self._emit = emit
        self._on_loaded = on_loaded
        self._pool = ThreadPool("net", 4, emit)

    def refresh(self, sub: Subscription) -> None:
        self._emit("busy", sub.id, True)
        self._pool.submit(self._download, sub)

    def _download(self, sub: Subscription) -> None:
        try:
            answer = fetch(sub.url, _parse_answer, sub.headers)
        except OSError as e:
            self._emit("busy", sub.id, False)
            self._emit("error", f"{sub.name}: не удалось загрузить подписку: {e}")
            return
        self._emit("busy", sub.id, False)
        if answer.refusal:
            # Список серверов не трогаем: заглушки заменили бы рабочие серверы групп.
            self._emit("error", f"{sub.name}: {_refusal_text(answer.refusal, sub)} (серверы не обновлены)")
            return
        if not (current := self._store.catalog.subscription(sub.id)):
            return  # подписку удалили, пока шла загрузка
        current.updated = time.time()
        self._store.catalog.set_servers(sub.id, answer.servers)
        self._store.save()
        self._emit("sub", sub.id)
        self._emit("groups")
        if answer.errors:
            self._emit("log", f"[{sub.name}] пропущено: " + "; ".join(answer.errors[:5]))
        if answer.servers:
            names = ", ".join(s.name for s in answer.servers[:3]) + (" …" if len(answer.servers) > 3 else "")
            self._emit("info", f"{sub.name}: серверов {len(answer.servers)} — {names}")
        else:
            self._emit("error", f"{sub.name}: в подписке не найдено серверов")
        self._on_loaded()

    def close(self) -> None:
        self._pool.close()
