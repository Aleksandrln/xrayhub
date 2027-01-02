"""Отвечают ли рабочие серверы групп: молчание по счётчикам трафика → запрос через группу → событие down."""
from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING

from common.events import Event
from common.parser.models import Server
from common.texts import T
from common.threads import ThreadPool
from engine.backoff import Backoff
from engine.status import GroupStats
from engine.xray.probe import Pings
from app.state.models import Group
from app.state.store import Store
from .ports import Ports

if TYPE_CHECKING:
    from app.controller import PostEvent

_SILENCE = 4         # с: запросы уходят, ответа нет — пора проверить
_CONFIRM = 2         # с между первой неудачей и второй проверкой: сервер мог перезапускаться
_SLOW = 1            # с: выбранный сервер молчит — пинг группы, не дожидаясь конца запроса
_CALM = 15           # с между проверками из-за молчания: UDP без ответов — не повод проверять чаще
_RECHECKS = (5, 10, 20, 30, 60)  # с: паузы проверок неотвечающего сервера
_REMIND = 300        # с: сервер то отвечает, то нет — событие down не чаще


class Health(StrEnum):
    CHECKING = "checking"  # ещё не проверен: только что выбран или поднят в ядре
    OK = "ok"            # отвечает
    DOWN = "down"        # не отвечает, а интернет есть
    OFFLINE = "offline"  # не отвечает никто, и напрямую тоже: похоже, нет интернета


@dataclass
class _Watch:
    """Наблюдение за рабочим сервером. Времена — time.monotonic()."""
    state: Health = Health.CHECKING
    checked: bool = False         # False — проверить сразу: сервер поднят в ядре или выбран ещё в одной группе
    silent: float | None = None   # с какого времени запросы уходят без ответа
    answered: float = 0           # последний ответ
    calm_until: float = 0
    recheck: Backoff = field(default_factory=lambda: Backoff(_RECHECKS))

    def due(self, now: float) -> bool:
        if not self.checked:
            return True
        if self.state != Health.OK:
            return self.recheck.due
        return self.silent is not None and now - self.silent >= _SILENCE and now >= self.calm_until


class HealthCheck:
    """Состояние — у сервера, а не у группы: общий сервер нескольких групп — одна проверка и одно уведомление.
    Часы — событие ядра stats (tick, раз в 2 с): ядро не работает — проверять нечего."""

    def __init__(self, store: Store, ports: Ports, pings: Pings, post_event: PostEvent) -> None:
        self._store, self._ports, self._pings = store, ports, pings
        self._post_event = post_event
        self._pool = ThreadPool("health", 4, post_event)
        self._watches: dict[str, _Watch] = {}   # id рабочего сервера → наблюдение
        self._checks: dict[str, _Watch] = {}   # id сервера → чьё наблюдение ждёт итога начатой проверки
        self._revs: deque[dict[str, int]] = deque(maxlen=2)  # id группы → HubGroup.rev на прошлых tick
        self._chosen: set[tuple[str, str]] = set()  # (id группы, id рабочего сервера) включённых групп
        self._told: dict[tuple[str, str], float] = {}  # те из них, о ком было событие down → когда
        self._known: set[tuple[str, str]] = set()   # о чьём нынешнем отказе событие уже было
        self._lock = threading.Lock()   # tick — из потока watchdog ядра, итоги проверок — из пула, sync — из любого

    def state(self, server_id: str) -> Health:
        w = self._watches.get(server_id)
        return w.state if w else Health.CHECKING

    def groups(self, server_id: str) -> list[Group]:
        """Работающие группы, рабочий сервер которых — этот."""
        held = self._ports.held()
        return [g for g in list(self._store.groups) if held.get(g.id) == server_id and self._ports.group_up(g)]

    def sync(self) -> None:
        """Группы могли измениться. Выбранный сервер проверяется заново, и о нём снова будет событие down, даже если
        с него ушли и сразу вернулись: tick этого не заметил бы. Начатая проверка при этом продолжается, а не
        начинается вторая. Не блокирует."""
        chosen = {(g.id, g.working) for g in list(self._store.groups) if g.enabled}
        with self._lock:
            new, self._chosen = chosen - self._chosen, chosen
            self._told = {x: at for x, at in self._told.items() if x in chosen}
            self._known &= chosen
            self._watch({sid for _, sid in chosen})
            for _, sid in new:
                self._watches[sid].checked = False   # сервер мог уже быть рабочим у другой группы

    def _watch(self, servers: Iterable[str]) -> None:
        """Наблюдать только за этими серверами; прежний итог остальных забыт. Под блокировкой."""
        old = self._watches
        self._watches = {sid: old.get(sid) or self._checks.get(sid) or _Watch() for sid in servers}
        for sid in old.keys() - self._watches.keys():
            old[sid].state, old[sid].silent = Health.CHECKING, None

    def tick(self, stats: dict[str, GroupStats]) -> None:
        """Трафик групп за интервал: ответ — сервер работает, запросы без ответа — проверка. Не блокирует."""
        now, held = time.monotonic(), self._ports.held()
        revs = {g: x.rev for g, x in self._ports.hub_groups().items()}
        traffic: dict[str, tuple[int, int]] = {}
        for g in list(self._store.groups):
            if (sid := held.get(g.id)) and self._ports.group_up(g):
                # сервер сменился посреди интервала или между чтением счётчиков и tick — ответы ещё прежнего сервера
                same = all(r.get(g.id) == revs.get(g.id) for r in self._revs)
                s, (up, down) = stats.get(g.id, GroupStats()) if same else GroupStats(), traffic.get(sid, (0, 0))
                traffic[sid] = up + s.up_bytes, down + s.down_bytes
        self._revs.append(revs)
        back, check = [], []
        with self._lock:
            self._watch(traffic)
            for sid, w in self._watches.items():
                up, down = traffic[sid]
                if down:
                    w.answered = now
                    if (was := self._recover(sid, w)) != Health.OK:
                        back.append((sid, was))
                elif up and w.silent is None:
                    w.silent = now
                if w.due(now):
                    check.append(sid)
        for sid, was in back:
            self._report_back(sid, was)
        self._begin(check)

    def start(self) -> None:
        """Ядро подняло выбранные серверы: проверить новые сразу, tick — только через 2 с. Не блокирует."""
        self._begin([sid for sid, w in list(self._watches.items()) if not w.checked and self.groups(sid)])

    def _begin(self, servers: list[str]) -> None:
        """Начать проверку серверов, у которых она ещё не идёт."""
        for sid in servers:
            with self._lock:
                if sid in self._checks or not (w := self._watches.get(sid)):
                    continue
                self._checks[sid] = w
            self._pool.submit(self._verify, sid, w)

    def _recover(self, sid: str, w: _Watch) -> Health:
        """Сервер ответил; возвращает прежнее состояние."""
        was, w.state, w.silent = w.state, Health.OK, None
        w.recheck.reset()
        if was != Health.OK:
            self._known = {x for x in self._known if x[1] != sid}
        return was

    def _verify(self, sid: str, w: _Watch) -> None:
        started, state = time.monotonic(), None
        try:
            state = self._probe(sid, w, started)
        finally:
            if w.checked:   # после первой, при запуске, — без паузы
                w.calm_until = time.monotonic() + _CALM
            if state is None:
                w.recheck.failed()   # не узнали: состояние прежнее, попытка — после паузы
            w.checked = True
            with self._lock:
                if self._checks.get(sid) is w:
                    del self._checks[sid]
        if state is not None:
            self._finish(sid, w, Health.OK if w.answered > started else state)

    def _probe(self, sid: str, w: _Watch, started: float) -> Health | None:
        """None — не узнать: сервер уже не рабочий, временный xray не запустился. С сервера ушли во время проверки —
        остальные серверы группы не пингуются."""
        if not (groups := self.groups(sid)):
            return None
        url, servers, pinged = self._store.settings.probe_url, {}, None   # pinged — итог check_now, None — не было

        def ping_group() -> None:
            """Вторая проверка — вместе с остальными серверами групп: на карточке сразу видно, на какой перейти."""
            nonlocal servers, pinged
            if not self._left(sid, w):
                servers = {s.id: s for g in groups for s in self._store.catalog.servers_of(g)}
                pinged = self._pings.check_now(list(servers.values()), self._ports.xray, url, self._ports.serving())

        # сервер только что выбран, и пользователь ждёт: долгий запрос пинг не задерживает
        slow = None if w.checked else (_SLOW, ping_group)
        if self._ports.answers(groups[0], url, slow):   # сервер один: через какую из групп — всё равно
            return Health.OK
        if w.state == Health.DOWN:
            return Health.DOWN
        if w.state != Health.OFFLINE and pinged is None:
            time.sleep(_CONFIRM)
            ping_group()
        if pinged is False or self._left(sid, w):
            return None
        alive = {s for s in servers if self._pings.alive(s)}
        if sid in alive:
            return Health.OK
        others = any(x.answered > started for x in list(self._watches.values()))
        if not (alive or others or self._pings.online(self._ports.xray, url)):
            return Health.OFFLINE
        # интернет мог появиться уже после первого запроса
        return Health.OK if w.state == Health.OFFLINE and self._ports.answers(groups[0], url) else Health.DOWN

    def _left(self, sid: str, w: _Watch) -> bool:
        """Сервер уже не рабочий: начатая проверка не нужна, вернутся к нему — будет новая."""
        with self._lock:
            if all(sid != x for _, x in self._chosen) and self._checks.get(sid) is w:
                del self._checks[sid]
            return self._checks.get(sid) is not w

    def _finish(self, sid: str, w: _Watch, state: Health) -> None:
        now, tell, groups = time.monotonic(), False, {(g.id, sid) for g in self.groups(sid)}
        with self._lock:
            if self._watches.get(sid) is not w:
                return   # за время проверки у группы сменился сервер или перезапустилось ядро
            was = w.state
            if state == Health.OK:
                self._recover(sid, w)
            else:
                w.state = state
                w.recheck.failed()
                if state == Health.DOWN:
                    groups &= self._chosen   # за время проверки группа могла уйти на другой сервер
                    # недавно уже было, а сервер снова упал — событие после паузы, если он так и не ответит
                    if tell := any(now - self._told.get(x, -math.inf) >= _REMIND for x in groups - self._known):
                        self._told |= dict.fromkeys(groups, now)
                        self._known |= groups
        if state == Health.OK != was:
            self._report_back(sid, was)
        elif state != was:
            self._log(sid, T.health.log_down if state == Health.DOWN else T.health.log_offline)
            self._post_event(Event.GROUPS)
        if tell:
            self._post_event(Event.DOWN, sid)

    def _report_back(self, sid: str, was: Health) -> None:
        if was != Health.CHECKING:
            self._log(sid, T.health.log_back)
        self._post_event(Event.GROUPS)
        # иначе у работающего остался бы «n/a»
        if (srv := self._server(sid)) and self._pings.ms.get(sid, 0) is None:
            self._pool.submit(self._pings.check_now, [srv], self._ports.xray, self._store.settings.probe_url,
                              self._ports.serving())

    def _server(self, sid: str) -> Server | None:
        groups = self.groups(sid)
        return self._store.catalog.resolve(groups[0]) if groups else None

    def _log(self, sid: str, text: str) -> None:
        groups = self.groups(sid)
        if srv := self._server(sid):
            self._post_event(Event.LOG, text.format(groups=", ".join(g.name for g in groups), server=srv.name))

    def close(self) -> None:
        self._pool.close()
