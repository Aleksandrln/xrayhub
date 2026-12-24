"""Соединения sing-box через Clash API: список, суммарная скорость, процесс соединения."""
from __future__ import annotations

import ipaddress
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from common import processes
from common.events import Event
from engine.singbox.program import ClashApi, ClashError
from common.texts import T
from common.threads import ThreadPool

if TYPE_CHECKING:
    from app.controller import PostEvent


@dataclass(frozen=True)
class Proc:
    """Процесс соединения: PID и строка запуска (пусто — нет доступа или сокет уже закрыт), имя exe родителя
    и предки от родителя вверх (pid, время запуска) — пусто, если их не искали или процесс завершился раньше."""
    pid: int = 0
    cmdline: str = ""
    parent: str = ""
    parents: tuple[tuple[int, float], ...] = ()


@dataclass(frozen=True)
class _Traffic:
    """Суммарная скорость, Б/с."""
    up: float = 0.0
    down: float = 0.0


@dataclass(frozen=True)
class _Totals:
    """Счётчики uploadTotal/downloadTotal на момент at (time.monotonic)."""
    at: float
    up: int
    down: int

    def speed(self, prev: _Totals) -> _Traffic:
        dt = max(self.at - prev.at, 1e-6)
        return _Traffic(max(self.up - prev.up, 0) / dt, max(self.down - prev.down, 0) / dt)


def _conn_totals(c: dict, at: float) -> _Totals:
    return _Totals(at, c.get("upload", 0), c.get("download", 0))


class Connections:
    """Один поток: опросы идут по очереди, скорость считается по приросту между соседними. Пока опрос в очереди
    или идёт, новый не ставится: медленный ответ не копит очередь. /traffic — поток, одним запросом его не прочитать.
    Каждый опрос — событие "conns"."""

    def __init__(self, post_event: PostEvent) -> None:
        self.items: list[dict] = []    # GET /connections → connections
        self.traffic = _Traffic()
        self.speeds: dict[str, _Traffic] = {}  # id соединения → скорость с прошлого опроса
        self.procs: dict[str, Proc] = {}  # id соединения → процесс (poll с procs); ищется один раз на соединение
        self._prev: _Totals | None = None
        self._post_event = post_event
        self._polling = False
        self._pool = ThreadPool("conns", 1, post_event)

    def poll(self, api: ClashApi | None, procs: bool = False, parents: bool = False) -> None:
        """procs — искать процессы новых соединений: нужно только странице «Соединения»; parents — ещё и их предков
        (Children.origins): только пока есть правило с дочерними процессами."""
        if not api:
            self.items, self.traffic, self.speeds, self.procs, self._prev = [], _Traffic(), {}, {}, None
            self._post_event(Event.CONNS)
            return
        if not self._polling:
            self._polling = True
            self._pool.submit(self._poll, api, procs, parents)

    def _poll(self, api: ClashApi, procs: bool, parents: bool) -> None:
        try:
            self._fetch(api, procs, parents)
        finally:
            self._polling = False
        self._post_event(Event.CONNS)

    def _fetch(self, api: ClashApi, procs: bool, parents: bool) -> None:
        try:
            data = api.connections()
        except ClashError as e:
            self.items, self.speeds, self._prev = [], {}, None
            self._post_event(Event.LOG, f"[xrayhub] Clash API: {e}")
        else:
            now = _Totals(time.monotonic(), data.get("uploadTotal", 0), data.get("downloadTotal", 0))
            items = data.get("connections") or []
            if self._prev:
                self.traffic = now.speed(self._prev)
                old = {c.get("id"): _conn_totals(c, self._prev.at) for c in self.items}
                self.speeds = {cid: _conn_totals(c, now.at).speed(old[cid])
                               for c in items if (cid := c.get("id")) in old}
            self._prev = now
            self.procs = self._find_procs(items, procs, parents)
            self.items = items

    def _find_procs(self, items: list[dict], find: bool, parents: bool = False) -> dict[str, Proc]:
        """Процесс — по локальному адресу соединения в таблицах сокетов (так его находит и sing-box). Таблицы
        читаются, только когда find и появились новые соединения, дерево процессов — ещё и с parents; строка
        запуска — одна на PID, пока у него есть соединения. Без find — только уже найденные."""
        ids = {c.get("id", ""): c for c in items}
        known = {cid: self.procs[cid] for cid in ids if cid in self.procs}
        new = {cid: c for cid, c in ids.items() if cid not in known}
        if not (find and new):
            return known
        owners, tree = processes.socket_owners(), processes.tree() if parents else {}
        cmds = {p.pid: p.cmdline for p in known.values() if p.pid}
        for cid, c in new.items():
            meta = c.get("metadata") or {}
            net, port = meta.get("network", "tcp"), int(meta.get("sourcePort") or 0)
            try:
                addr = str(ipaddress.ip_address(meta.get("sourceIP") or ""))
            except ValueError:
                addr = ""
            pid = owners.get((net, addr, port)) or owners.get((net, "", port)) or 0
            if pid and pid not in cmds:
                cmds[pid] = processes.command_line(pid)
            chain = list(processes.ancestors(tree, pid)) if pid else []
            known[cid] = Proc(pid, cmds.get(pid, ""), chain[0][1].name if chain else "",
                              tuple((p, n.started) for p, n in chain))
        return known

    def disconnect(self, api: ClashApi | None, ids: list[str] | None = None) -> None:
        """Разорвать соединения по id; None — все."""
        if api:
            self._pool.submit(self._disconnect, api, ids)

    def _disconnect(self, api: ClashApi, ids: list[str] | None) -> None:
        """Разрывают со страницы «Соединения»: опрос после — с поиском процессов."""
        try:
            for cid in ids if ids is not None else [""]:
                api.disconnect(cid)
        except ClashError as e:
            self._post_event(Event.ERROR, T.conns.close_failed.format(error=e))
        self._fetch(api, True)
        self._post_event(Event.CONNS)

    def close(self) -> None:
        self._pool.close()
