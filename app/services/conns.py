"""Соединения роутера sing-box: список, скорость, строки запуска процессов."""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, fields
from typing import TYPE_CHECKING, Self

from common import processes
from common.events import Event
from common.texts import T
from common.threads import ThreadPool
from engine.singbox.program import RouterError

if TYPE_CHECKING:
    from app.controller import PostEvent


@dataclass(frozen=True)
class Conn:
    """Соединение из ответа роутера на команду conns (docs/router.md); пустых полей в ответе нет."""
    id: int
    action: str                   # куда идёт: "direct", "block" или "group" (group — id группы)
    group: str = ""
    rule: str = ""                # id правила XrayHub; "" — protect
    reason: str = ""              # почему это правило: "exe", "folder", "child", "site", "others",
                                  # "protect" (ядро XrayHub)
    by: str = ""                  # "child": путь exe предка, чьё это правило
    network: str = "tcp"
    source: str = ""              # адрес:порт
    host: str = ""
    ip: str = ""
    port: int = 0
    pid: int = 0
    chain: tuple[str, ...] = ()   # пути exe: программа и её предки
    started: int = 0              # Unix, мс
    up: int = 0                   # байт
    down: int = 0

    @classmethod
    def _from_answer(cls, d: dict) -> Self:
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in names} | {"chain": tuple(d.get("chain") or ())})


@dataclass(frozen=True)
class _Traffic:
    """Скорость, Б/с."""
    up: float = 0.0
    down: float = 0.0


@dataclass(frozen=True)
class _Totals:
    """Счётчики трафика на момент at (time.monotonic)."""
    at: float
    up: int
    down: int

    def speed(self, prev: _Totals) -> _Traffic:
        dt = max(self.at - prev.at, 1e-6)
        return _Traffic(max(self.up - prev.up, 0) / dt, max(self.down - prev.down, 0) / dt)


class Connections:
    """Один поток: опросы идут по очереди, скорость считается по приросту между соседними. Пока опрос в очереди
    или идёт, новый не ставится: медленный ответ не копит очередь. Каждый опрос — событие "conns"."""

    def __init__(self, ask: Callable[[dict], dict], post_event: PostEvent) -> None:
        """ask — команда роутеру (Tun.ask)."""
        self.items: list[Conn] = []
        self.traffic = _Traffic()
        self.speeds: dict[int, _Traffic] = {}  # id соединения → скорость с прошлого опроса
        self.cmdlines: dict[int, str] = {}  # PID → строка запуска, читается раз, пока у процесса есть соединения
        self._totals: dict[int, _Totals] = {}  # id соединения → счётчики прошлого опроса
        self._prev: _Totals | None = None
        self._ask, self._post_event = ask, post_event
        self._polling = False
        self._pool = ThreadPool("conns", 1, post_event)

    def _forget(self) -> None:
        self.items, self.traffic, self.speeds, self._totals, self._prev = [], _Traffic(), {}, {}, None

    def poll(self, running: bool, cmdlines: bool = False) -> None:
        """running — роутер работает; cmdlines — читать строки запуска: нужны только странице «Соединения»."""
        if not running:
            self._forget()
            self.cmdlines = {}
            self._post_event(Event.CONNS)
            return
        if not self._polling:
            self._polling = True
            self._pool.submit(self._poll, cmdlines)

    def _poll(self, cmdlines: bool) -> None:
        try:
            self._fetch(cmdlines)
        finally:
            self._polling = False
        self._post_event(Event.CONNS)

    def _fetch(self, cmdlines: bool) -> None:
        try:
            data = self._ask({"cmd": "conns"})
        except RouterError as e:
            self._forget()
            self._post_event(Event.LOG, T.conns.poll_failed.format(error=e))
            return
        at = time.monotonic()
        items = [Conn._from_answer(c) for c in data.get("conns") or []]
        now = _Totals(at, data.get("up", 0), data.get("down", 0))
        totals = {c.id: _Totals(at, c.up, c.down) for c in items}
        if self._prev:
            self.traffic = now.speed(self._prev)
        self.speeds = {i: t.speed(old) for i, t in totals.items() if (old := self._totals.get(i))}
        self._prev, self._totals = now, totals
        known = self.cmdlines
        self.cmdlines = {pid: known[pid] if pid in known else processes.command_line(pid)
                         for pid in {c.pid for c in items if c.pid} if cmdlines or pid in known}
        self.items = items

    def disconnect(self, ids: list[int] | None = None) -> None:
        """Разорвать соединения по id; None — все."""
        self._pool.submit(self._disconnect, ids)

    def _disconnect(self, ids: list[int] | None) -> None:
        """Разрывают со страницы «Соединения»: опрос после — со строками запуска."""
        try:
            self._ask({"cmd": "close", "all": True} if ids is None else {"cmd": "close", "ids": ids})
        except RouterError as e:
            self._post_event(Event.ERROR, T.conns.close_failed.format(error=e))
        self._fetch(True)
        self._post_event(Event.CONNS)

    def close(self) -> None:
        self._pool.close()
