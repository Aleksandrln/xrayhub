"""Загрузка подписок в фоне: пути — common.fetch.any_way; добавление серверов по ссылке."""
from __future__ import annotations

import functools
import math
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable

from common import certpin
from common.events import Event
from common.fetch import GroupPort, any_way, fetch
from common.parser.models import Server, ob_address, ob_tls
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


type _TlsAt = tuple[str, int, str]  # адрес, порт, имя в TLS


@dataclass
class _Pins:
    pinned: list[str] = field(default_factory=list)   # самоподписанный сертификат закреплён
    failed: list[str] = field(default_factory=list)   # сертификат не получен: сервер с самоподписанным не подключится
    changed: list[str] = field(default_factory=list)  # пин отличается от прежнего у того же адреса


def _tls_at(tls: dict, host: str, port: int) -> _TlsAt:
    return host, port, tls.get("serverName") or host


def _old_pins(servers: list[Server]) -> dict[_TlsAt, str]:
    out = {}
    for ob in (ob for s in servers for ob in s.outbounds):
        tls = ob_tls(ob)
        if pin := tls.get("pinnedPeerCertSha256"):
            out[_tls_at(tls, *ob_address(ob))] = pin
    return out


def _pin(servers: list[Server], old: list[Server]) -> _Pins:
    """Вместо allowInsecure — пин сертификата, полученного сейчас (Server.insecure_tls): доверенному системой
    сертификату пин не нужен. Пин обновляется при каждой загрузке подписки: смена сертификата у того же адреса —
    в changed; не получен — остаётся прежний, иначе работающий сервер перестал бы подключаться."""
    res, old_pins = _Pins(), _old_pins(old)

    @functools.cache
    def certificate(at: _TlsAt) -> str | bool | None:
        """Пин; None — сертификат доверенный, False — не получен."""
        try:
            return certpin.untrusted_sha256(*at)
        except (OSError, ValueError):
            return old_pins.get(at, False)

    for s in servers:
        pins = {}  # адрес → пин, как у certificate
        for tls, host, port in s.insecure_tls():
            at = _tls_at(tls, host, port)
            pin = pins[at] = certificate(at)
            if pin is not False:
                tls.pop("allowInsecure")
            if pin:
                tls["pinnedPeerCertSha256"] = pin
        if False in pins.values():
            res.failed.append(s.name)
        elif any(pins.values()):
            res.pinned.append(s.name)
            if any(pin and old_pins.get(at, pin) != pin for at, pin in pins.items()):
                res.changed.append(s.name)
    return res


def _fresh(at: float, period: float) -> bool:
    """С момента at прошло меньше period. at в будущем (часы перевели назад) — нет."""
    return 0 <= time.time() - at < period


def _names(names: list[str]) -> str:
    return ", ".join(names[:3]) + (" …" if len(names) > 3 else "")


class Loader:
    """До четырёх подписок одновременно. Серверы подписки заменяются в store, затем вызывается on_loaded.
    group_port — для common.fetch.any_way."""

    def __init__(self, store: Store, post_event: PostEvent, on_loaded: Callable[[], None],
                 group_port: GroupPort) -> None:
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
        if auto:
            self._post_event(Event.LOG, T.app.log_error + text)
        else:
            self._post_event(Event.ERROR, text)

    def _load_servers(self, sub: Subscription, auto: bool) -> None:
        try:
            answer = any_way(fetch, sub.url, _parse_answer, sub.headers, group_port=self._group_port,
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
        self._report(sub, answer, pins, gone, auto)
        self._on_loaded()

    def _report(self, sub: Subscription, answer: _Answer, pins: _Pins, gone: list[Server], auto: bool) -> None:
        """Итог удачной загрузки — в лог и тост."""
        if answer.errors:
            self._post_event(Event.LOG, T.subs.skipped.format(name=sub.name, errors="; ".join(answer.errors[:5])))
        for kind, text, names in ((Event.LOG, T.subs.gone, [s.name for s in gone]),
                                  (Event.LOG, T.subs.pinned, pins.pinned),
                                  (Event.LOG, T.subs.insecure, pins.failed),
                                  (Event.ERROR, T.subs.pin_changed, pins.changed),
                                  (Event.LOG if auto else Event.INFO, T.subs.loaded, [s.name for s in answer.servers])):
            if names:
                self._post_event(kind, text.format(name=sub.name, n=len(names), names=_names(names)))

    def close(self) -> None:
        self._pool.close()
