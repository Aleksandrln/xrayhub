"""Соединения sing-box через Clash API: список, суммарная скорость, процесс соединения, правило XrayHub."""
from __future__ import annotations

import ipaddress
import time
from dataclasses import dataclass
from pathlib import PurePath, PureWindowsPath
from typing import TYPE_CHECKING

from common import winapi
from common.runtime.singbox import ClashApi, ClashError
from common.threads import ThreadPool
from engine.singconf import port_items
from app.state.models import Rule

if TYPE_CHECKING:
    from app.controller import Emit


@dataclass(frozen=True)
class Proc:
    """Процесс соединения: PID и строка запуска (пусто — нет доступа или сокет уже закрыт)."""
    pid: int = 0
    cmdline: str = ""


def _ip_in(ip: str, nets: list[str]) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
        return any(addr in ipaddress.ip_network(n, strict=False) for n in nets)
    except ValueError:
        return False


def _port_in(port: int, ports: list[int | str]) -> bool:
    try:
        single, ranges = port_items(ports)
    except ValueError:
        return False
    return port in single or any(int(a or 1) <= port <= int(b or 65535) for a, b in (r.split(":") for r in ranges))


def match_rule(rules: list[Rule], meta: dict) -> Rule | None:
    """Первое включённое правило, условия которого выполняются для соединения (metadata Clash API), — так же,
    как проверяет sing-box: приложение — имя exe или полный путь без учёта регистра, хост — суффикс домена,
    IP — подсеть, порт — порт или диапазон назначения."""
    path = meta.get("processPath") or ""
    keys = {path.lower(), (PureWindowsPath(path) if "\\" in path else PurePath(path)).name.lower()} - {""}
    host, ip = (meta.get("host") or "").lower(), meta.get("destinationIP") or ""
    port = int(meta.get("destinationPort") or 0)
    for r in rules:
        if not r.enabled:
            continue
        if r.processes and keys.isdisjoint(p.strip().strip('"').lower() for p in r.processes):
            continue
        if r.domains and not any(host == d.lower().lstrip(".") or host.endswith("." + d.lower().lstrip("."))
                                 for d in r.domains):
            continue
        if r.ip_cidr and not _ip_in(ip, r.ip_cidr):
            continue
        if r.ports and not _port_in(port, r.ports):
            continue
        return r
    return None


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


class Connections:
    """Один поток: опросы идут по очереди, скорость считается по приросту между соседними.
    /traffic — поток, одним запросом его не прочитать. Каждый опрос — событие "conns"."""

    def __init__(self, emit: Emit) -> None:
        self.items: list[dict] = []    # GET /connections → connections
        self.traffic = _Traffic()
        self.speeds: dict[str, _Traffic] = {}  # id соединения → скорость с прошлого опроса
        self.procs: dict[str, Proc] = {}  # id соединения → процесс; ищется один раз, когда соединение появилось
        self._prev: _Totals | None = None
        self._emit = emit
        self._pool = ThreadPool("conns", 1, emit)

    def poll(self, api: ClashApi | None) -> None:
        if not api:
            self.items, self.traffic, self.speeds, self.procs, self._prev = [], _Traffic(), {}, {}, None
            self._emit("conns")
            return
        self._pool.submit(self._poll, api)

    def _poll(self, api: ClashApi) -> None:
        try:
            data = api.connections()
        except ClashError as e:
            self.items, self.speeds, self._prev = [], {}, None
            self._emit("log", f"[xrayhub] Clash API: {e}")
        else:
            now = _Totals(time.monotonic(), data.get("uploadTotal", 0), data.get("downloadTotal", 0))
            items = data.get("connections") or []
            if self._prev:
                self.traffic = now.speed(self._prev)
                old = {c.get("id"): c for c in self.items}
                self.speeds = {c.get("id", ""): _Totals(now.at, c.get("upload", 0), c.get("download", 0)).speed(
                    _Totals(self._prev.at, o.get("upload", 0), o.get("download", 0)))
                    for c in items if (o := old.get(c.get("id")))}
            self._prev = now
            self.procs = self._find_procs(items)
            self.items = items
        self._emit("conns")

    def _find_procs(self, items: list[dict]) -> dict[str, Proc]:
        """Процесс — по локальному адресу соединения в таблицах сокетов (так его находит и sing-box); таблицы
        читаются, только когда появились новые соединения."""
        known = {c.get("id", ""): self.procs[c.get("id", "")] for c in items if c.get("id", "") in self.procs}
        new = [c for c in items if c.get("id", "") not in known]
        if not new:
            return known
        owners = winapi.socket_owners()
        cmds: dict[int, str] = {}
        for c in new:
            meta = c.get("metadata") or {}
            net, port = meta.get("network", "tcp"), int(meta.get("sourcePort") or 0)
            try:
                addr = str(ipaddress.ip_address(meta.get("sourceIP") or ""))
            except ValueError:
                addr = ""
            pid = owners.get((net, addr, port)) or owners.get((net, "", port)) or 0
            if pid and pid not in cmds:
                cmds[pid] = winapi.command_line(pid)
            known[c.get("id", "")] = Proc(pid, cmds.get(pid, ""))
        return known

    def disconnect(self, api: ClashApi | None, ids: list[str] | None = None) -> None:
        """Разорвать соединения по id; None — все."""
        if api:
            self._pool.submit(self._disconnect, api, ids)

    def _disconnect(self, api: ClashApi, ids: list[str] | None) -> None:
        try:
            for cid in ids if ids is not None else [""]:
                api.disconnect(cid)
        except ClashError as e:
            self._emit("error", f"Не удалось разорвать соединение: {e}")
        self._poll(api)

    def close(self) -> None:
        self._pool.close()
