"""Загрузка подписок в фоне: пути — common.fetch.any_way; добавление серверов по ссылке."""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable

from common import certpin
from common.events import Event
from common.fetch import any_way, fetch
from common.parser.models import Server, ob_address
from common.parser.parse import parse_text
from common.texts import T
from common.threads import ThreadPool
from app.state.catalog import MANUAL
from app.state.models import SubInfo, Subscription
from app.state.store import Store

if TYPE_CHECKING:
    from email.message import Message

    from app.controller import PostEvent

# Обновление по расписанию, с: период, если его не задала панель; границы заданного; повтор после неудачи.
_DEFAULT_PERIOD = 12 * 3600
_PERIOD_MIN, _PERIOD_MAX = 3600, 7 * 86400
_RETRY = 1800

_MAX_EXPIRE = 32_500_000_000  # с: localtime Windows — до 3000 года; дальше — «бессрочно» или не секунды


@dataclass
class _Answer:
    """Ответ панели. refusal — заголовок Remnawave, с которым панель вместо серверов отдаёт заглушки
    («Приложение не поддерживается»): x-hwid-not-supported (нет или не принят HWID),
    x-hwid-max-devices-reached (лимит устройств). Пусто — ответ настоящий."""
    servers: list[Server]
    errors: list[str]    # строки, которые не удалось разобрать
    refusal: str = ""
    info: SubInfo = field(default_factory=SubInfo)


def _amount(text: str) -> float:
    """Неотрицательное число или 0."""
    try:
        n = float(text)
    except ValueError:
        return 0
    return n if math.isfinite(n) and n > 0 else 0


def _parse_info(headers: Message) -> SubInfo:
    """subscription-userinfo: «upload=1; download=2; total=3; expire=4» и profile-update-interval."""
    pairs = (p.partition("=") for p in headers.get("subscription-userinfo", "").split(";"))
    d = {k.strip().lower(): _amount(v) for k, _, v in pairs}
    expire = d.get("expire", 0)
    return SubInfo(int(d.get("upload", 0) + d.get("download", 0)), int(d.get("total", 0)),
                   expire if expire < _MAX_EXPIRE else 0, _amount(headers.get("profile-update-interval", "")))


def _parse_answer(body: str, headers: Message) -> _Answer:
    refusal = next((h for h in ("x-hwid-max-devices-reached", "x-hwid-not-supported")
                    if headers.get(h, "").lower() == "true"), "")
    return _Answer(*parse_text(body), refusal, _parse_info(headers))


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
    changed: list[str] = field(default_factory=list)  # пин отличается от прежнего у того же адреса


def _old_pins(servers: list[Server]) -> dict[tuple[str, int, str], str]:
    """(адрес, порт, имя в TLS) → пин."""
    out = {}
    for s in servers:
        for ob in [s.outbound] if s.outbound else (s.config or {}).get("outbounds") or []:
            tls = (ob.get("streamSettings") or {}).get("tlsSettings") or {}
            if pin := tls.get("pinnedPeerCertSha256"):
                host, port = ob_address(ob)
                out[host, port, tls.get("serverName") or host] = pin
    return out


def _pin(servers: list[Server], old: list[Server]) -> _Pins:
    """Вместо allowInsecure — пин сертификата, полученного сейчас (Server.insecure_tls): доверенному системой
    сертификату пин не нужен. Пин обновляется при каждой загрузке подписки: смена сертификата у того же адреса —
    в changed; не получен — остаётся прежний, иначе работающий сервер перестал бы подключаться."""
    res = _Pins()
    cache: dict[tuple[str, int, str], str | bool | None] = {}  # пин; None — доверенный; False — не получен
    old_pins = _old_pins(old)
    for s in servers:
        targets = s.insecure_tls()
        if not targets:
            continue
        got, ok, changed = [], True, False
        for tls, host, port in targets:
            key = (host, port, tls.get("serverName") or host)
            if key not in cache:
                try:
                    cache[key] = certpin.untrusted_sha256(*key)
                except (OSError, ValueError):
                    cache[key] = old_pins.get(key, False)
            if cache[key] is False:
                ok = False
                continue
            tls.pop("allowInsecure")
            if isinstance(pin := cache[key], str):
                tls["pinnedPeerCertSha256"] = pin
                got.append(pin)
                changed |= old_pins.get(key, pin) != pin
        if not ok:
            res.failed.append(s.name)
        elif got:
            res.pinned.append(s.name)
            if changed:
                res.changed.append(s.name)
    return res


def _fresh(at: float, period: float) -> bool:
    """С момента at прошло меньше period. at в будущем (часы перевели назад) — нет."""
    return 0 <= time.time() - at < period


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
        self._tried: dict[str, float] = {}   # id подписки → начало последней загрузки (time.time)
        self.errors: dict[str, str] = {}     # id подписки → почему не удалась последняя загрузка

    @property
    def loading(self) -> bool:
        return bool(self._loading)

    def due(self, sub: Subscription) -> bool:
        """Пора обновить по расписанию: прошёл период панели (нет — _DEFAULT_PERIOD), после неудачи — ещё и _RETRY."""
        period = min(max(sub.info.interval * 3600, _PERIOD_MIN), _PERIOD_MAX) if sub.info.interval else _DEFAULT_PERIOD
        return not (sub.id in self._loading or _fresh(sub.updated, period)
                    or _fresh(self._tried.get(sub.id, 0), _RETRY))

    def refresh(self, sub: Subscription, auto: bool = False) -> None:
        """Подписка, которая уже загружается, второй раз не ставится. auto — по расписанию: итог и ошибки — только
        в лог."""
        if sub.id in self._loading:
            return
        self._loading.add(sub.id)
        self._tried[sub.id] = time.time()
        self._post_event(Event.BUSY, sub.id, True)
        self._pool.submit(self._download, sub, auto)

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

    def _download(self, sub: Subscription, auto: bool) -> None:
        try:
            self._load_servers(sub, auto)
        finally:
            self._loading.discard(sub.id)
            self._post_event(Event.BUSY, sub.id, False)

    def _fail(self, sub: Subscription, text: str, auto: bool) -> None:
        self.errors[sub.id] = text
        self._post_event(Event.LOG if auto else Event.ERROR, text)

    def _load_servers(self, sub: Subscription, auto: bool) -> None:
        try:
            answer = any_way(fetch, sub.url, _parse_answer, sub.headers, port=self._group_port(),
                             on_fallback=lambda way, errors: self._post_event(
                                 Event.LOG, T.subs.fallback.format(name=sub.name, way=way, errors=errors)))
        except (OSError, ValueError) as e:  # ValueError — недопустимый URL или заголовок
            self._fail(sub, T.subs.load_failed.format(name=sub.name, error=e), auto)
            return
        if answer.refusal or not answer.servers:
            # Список серверов не трогаем: заглушки или пустота заменили бы рабочие серверы групп.
            self._fail(sub, T.subs.refused.format(name=sub.name, reason=_refusal_text(answer.refusal, sub))
                       if answer.refusal else T.subs.no_servers.format(name=sub.name), auto)
            if answer.info != SubInfo() and (current := self._store.catalog.subscription(sub.id)):
                current.info = answer.info  # срок или трафик закончились — видно, почему нет серверов
                self._store.save()
            return
        pins = _pin(answer.servers, self._store.catalog.servers_in(sub.id))
        if not (current := self._store.catalog.subscription(sub.id)):
            return  # подписку удалили, пока шла загрузка
        self.errors.pop(sub.id, None)
        current.updated, current.info = time.time(), answer.info
        gone = self._store.set_servers(sub.id, answer.servers)
        self._store.save()
        self._post_event(Event.SUB, sub.id)
        self._post_event(Event.GROUPS)
        if answer.errors:
            self._post_event(Event.LOG, T.subs.skipped.format(name=sub.name, errors="; ".join(answer.errors[:5])))
        if gone:
            self._post_event(Event.LOG, T.subs.gone.format(name=sub.name, names=_names([s.name for s in gone])))
        if pins.pinned:
            self._post_event(Event.LOG, T.subs.pinned.format(name=sub.name, n=len(pins.pinned),
                                                             names=_names(pins.pinned)))
        if pins.failed:
            self._post_event(Event.LOG, T.subs.insecure.format(name=sub.name, n=len(pins.failed),
                                                               names=_names(pins.failed)))
        if pins.changed:
            self._post_event(Event.ERROR, T.subs.pin_changed.format(name=sub.name, names=_names(pins.changed)))
        self._post_event(Event.LOG if auto else Event.INFO,
                         T.subs.loaded.format(name=sub.name, n=len(answer.servers),
                                              names=_names([s.name for s in answer.servers])))
        self._on_loaded()

    def close(self) -> None:
        self._pool.close()
