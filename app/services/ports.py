"""Порты xray: набор «порт → сервер» → фрагменты для ядра, состояние ядра и портов."""
from __future__ import annotations

import itertools
from dataclasses import dataclass
from typing import TYPE_CHECKING, Iterator

from common.parser.models import Server
from common.runtime import exes
from engine import xrayconf
from engine.core import State, Status, XrayCore
from app.state.models import Group, Settings

if TYPE_CHECKING:
    from app.controller import PostEvent


@dataclass(frozen=True)
class _Port:
    key: tuple[str, str, str]   # (server_id, raw, listen): при том же ключе фрагмент не пересоздаётся
    fragment: xrayconf.Fragment


def _plan(want: dict[int, Server], prev: dict[int, _Port], gen: Iterator[int],
          listen: str) -> tuple[dict[int, _Port], dict[int, str]]:
    """Фрагменты портов и ошибки по портам. Неизменённый порт получает прежний фрагмент:
    с новым gen ядро увидело бы новые теги и переключило порт заново."""
    ports, errors = {}, {}
    for port, srv in want.items():
        key = (srv.id, srv.raw, listen)
        if (p := prev.get(port)) and p.key == key:
            ports[port] = p
            continue
        try:
            ports[port] = _Port(key, xrayconf.fragment(srv, port, next(gen), listen))
        except (ValueError, KeyError, TypeError) as e:
            errors[port] = f"конфиг сервера не поддерживается: {e}"
    return ports, errors


class Ports:
    """Один процесс xray на все порты. Методы блокирующие, как у XrayCore: вызываются только
    в однопоточном пуле Controller._ops, изменения ядра строго по очереди."""

    def __init__(self, settings: Settings, post_event: PostEvent) -> None:
        self._post_event = post_event
        self.status = Status()
        self.errors: dict[int, str] = {}     # порт → почему не поднят
        self.stats: dict[int, dict] = {}     # порт → скорость и объём (событие ядра "stats")
        self._gen = itertools.count(1)
        self._ports: dict[int, _Port] = {}   # что передано ядру
        self._xray = ""
        self.core = self._new_core(settings)

    def _new_core(self, s: Settings) -> XrayCore:
        self._xray = s.xray_path
        return XrayCore(s.xray_path, self._on_core, s.loglevel, s.probe_url)

    def up(self, port: int) -> bool:
        """Порт передан ядру и не занят другой программой: на него можно слать трафик."""
        return port in self._ports and port not in self.errors

    def group_up(self, g: Group) -> bool:
        """Порт группы передан ядру и не занят другой программой: на него можно слать трафик."""
        return bool(g.port and g.enabled and self.up(g.port))

    def apply(self, want: dict[int, Server], listen: str) -> None:
        """Привести ядро к набору «порт → сервер»; пустой набор останавливает ядро."""
        if not want:
            if self.status.state != State.STOPPED:
                self.core.stop()
            self._ports.clear()
            self.core.apply({})
            self.errors.clear()
            self._post_event("groups")
            return

        ok, msg = exes.check_xray(self._xray)
        if not ok:
            self._post_event("error", msg)
            return

        for port in [p for p in self.errors if p not in want]:
            del self.errors[port]
        self._ports, errors = _plan(want, self._ports, self._gen, listen)
        self.errors.update(errors)
        self.core.apply({port: p.fragment for port, p in self._ports.items()})
        if self.status.state == State.STOPPED:
            self.core.start()
        self._post_event("groups")

    def restart(self, settings: Settings) -> None:
        """Новое ядро (путь к xray, loglevel, адрес проверки). Порты передаются заново следующим apply."""
        self.core.stop()
        self._ports.clear()
        self.core = self._new_core(settings)

    def close(self) -> None:
        self.core.stop()

    def _on_core(self, kind: str, data: dict) -> None:
        if kind == "state":
            self.status = Status(data["state"], data["detail"])
            self._post_event("core")
        elif kind == "log":
            self._post_event("log", data["line"])
        elif kind == "stats":
            self.stats = data["ports"]
            self._post_event("stats", data.get("sys", {}))
        elif kind == "port":
            if data["ok"]:
                self.errors.pop(data["port"], None)
            else:
                self.errors[data["port"]] = data["error"]
            self._post_event("groups")
