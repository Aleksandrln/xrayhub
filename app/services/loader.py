"""Загрузка подписок в фоне: пути — common.fetch.any_way; добавление серверов по ссылке."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable

from common import certpin
from common.events import Event
from common.fetch import any_way, fetch
from common.parser.models import Server
from common.parser.parse import parse_text
from common.texts import T
from common.threads import ThreadPool
from app.state.catalog import MANUAL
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


@dataclass
class _Pins:
    pinned: list[str] = field(default_factory=list)   # самоподписанный сертификат закреплён
    failed: list[str] = field(default_factory=list)   # сертификат не получен: сервер с самоподписанным не подключится
    changed: list[str] = field(default_factory=list)  # пин отличается от прежнего у той же ссылки


def _pins_of(s: Server) -> set[str]:
    obs = [s.outbound] if s.outbound else (s.config or {}).get("outbounds") or []
    return {p for ob in obs if (p := ((ob.get("streamSettings") or {}).get("tlsSettings") or {})
                                .get("pinnedPeerCertSha256"))}


def _pin(servers: list[Server], old: list[Server]) -> _Pins:
    """Вместо allowInsecure — пин сертификата, полученного сейчас (Server.insecure_tls): доверенному системой
    сертификату пин не нужен. Пин обновляется при каждой загрузке подписки: смена сертификата у той же ссылки —
    в changed."""
    res = _Pins()
    cache: dict[tuple[str, int, str], str | bool | None] = {}  # пин; None — доверенный; False — не получен
    old_pins = {o.raw: _pins_of(o) for o in old}
    for s in servers:
        targets = s.insecure_tls()
        if not targets:
            continue
        got, ok = [], True
        for tls, host, port in targets:
            key = (host, port, tls.get("serverName") or host)
            if key not in cache:
                try:
                    cache[key] = certpin.untrusted_sha256(*key)
                except (OSError, ValueError):
                    cache[key] = False
            if cache[key] is False:
                ok = False
                continue
            tls.pop("allowInsecure")
            if isinstance(pin := cache[key], str):
                tls["pinnedPeerCertSha256"] = pin
                got.append(pin)
        if not ok:
            res.failed.append(s.name)
        elif got:
            res.pinned.append(s.name)
            if (prev := old_pins.get(s.raw)) and not prev & set(got):
                res.changed.append(s.name)
    return res


def _names(names: list[str]) -> str:
    return ", ".join(names[:3]) + (" …" if len(names) > 3 else "")


class Loader:
    """До четырёх подписок одновременно. Серверы подписки заменяются в store, затем вызывается on_loaded.
    group_port() — порт работающей группы, 0 — нет такой."""

    def __init__(self, store: Store, post_event: PostEvent, on_loaded: Callable[[], None],
                 group_port: Callable[[], int]) -> None:
        self._store = store
        self._post_event = post_event
        self._on_loaded = on_loaded
        self._group_port = group_port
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

    def add_servers(self, servers: list[Server]) -> None:
        """Серверы без подписки — в MANUAL. В фоне: пин сертификата запрашивает сервер."""
        self._pool.submit(self._add_servers, servers)

    def _add_servers(self, servers: list[Server]) -> None:
        pins = _pin(servers, [])
        self._store.add_manual(servers)
        self._store.save()
        self._post_event(Event.SUB, MANUAL)
        self._post_event(Event.GROUPS)
        if pins.pinned:
            self._post_event(Event.LOG, T.subs.pinned.format(name=T.subs.manual, n=len(pins.pinned),
                                                             names=_names(pins.pinned)))
        self._post_event(Event.INFO, T.subs.added.format(names=_names([s.name for s in servers])))
        if pins.failed:  # повторной загрузки, как у подписки, не будет
            self._post_event(Event.ERROR, T.subs.insecure_manual.format(names=_names(pins.failed)))
        self._on_loaded()

    def _download(self, sub: Subscription) -> None:
        try:
            self._load_servers(sub)
        finally:
            self._loading.discard(sub.id)

    def _load_servers(self, sub: Subscription) -> None:
        try:
            answer = any_way(fetch, sub.url, _parse_answer, sub.headers, port=self._group_port(),
                             on_fallback=lambda way, errors: self._post_event(
                                 Event.LOG, T.subs.fallback.format(name=sub.name, way=way, errors=errors)))
        except (OSError, ValueError) as e:  # ValueError — недопустимый URL или заголовок
            self._post_event(Event.BUSY, sub.id, False)
            self._post_event(Event.ERROR, T.subs.load_failed.format(name=sub.name, error=e))
            return
        pins = _Pins() if answer.refusal else _pin(answer.servers, self._store.catalog.servers_in(sub.id))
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
        if pins.pinned:
            self._post_event(Event.LOG, T.subs.pinned.format(name=sub.name, n=len(pins.pinned),
                                                             names=_names(pins.pinned)))
        if pins.failed:
            self._post_event(Event.LOG, T.subs.insecure.format(name=sub.name, n=len(pins.failed),
                                                               names=_names(pins.failed)))
        if pins.changed:
            self._post_event(Event.ERROR, T.subs.pin_changed.format(name=sub.name, names=_names(pins.changed)))
        if answer.servers:
            names = _names([s.name for s in answer.servers])
            self._post_event(Event.INFO, T.subs.loaded.format(name=sub.name, n=len(answer.servers), names=names))
        else:
            self._post_event(Event.ERROR, T.subs.no_servers.format(name=sub.name))
        self._on_loaded()

    def close(self) -> None:
        self._pool.close()
