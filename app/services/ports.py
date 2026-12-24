"""Порты групп: набор «порт → сервер» → фрагменты основного xray и передние процессы портов; состояние ядра
и портов."""
from __future__ import annotations

import itertools
import secrets
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, Iterator

from common import loopback
from common.events import Event
from common.parser.models import Server
from common.texts import T
from engine.status import CoreEvent, PortStats, State, Status
from engine.xray import config as xray_config
from engine.xray.core import XrayCore
from engine.xray.front import Fronts, FrontSpec
from app.state.models import Group, Settings

if TYPE_CHECKING:
    from app.controller import PostEvent


@dataclass(frozen=True)
class _Port:
    key: tuple[str, str]   # (server_id, digest): при том же ключе фрагмент не пересоздаётся
    fragment: xray_config.Fragment


def _plan(want: dict[int, Server], prev: dict[int, _Port],
          gen: Iterator[int]) -> tuple[dict[int, _Port], dict[int, str]]:
    """Фрагменты портов и ошибки по портам. Неизменённый порт получает прежний фрагмент:
    с новым gen ядро увидело бы новые теги и переключило порт заново."""
    ports, errors = {}, {}
    for port, srv in want.items():
        key = (srv.id, xray_config.digest(srv))
        if (p := prev.get(port)) and p.key == key:
            ports[port] = p
            continue
        try:
            ports[port] = _Port(key, xray_config.fragment(srv, port, next(gen)))
        except (ValueError, KeyError, TypeError) as e:
            errors[port] = T.xray.unsupported.format(error=e)
    return ports, errors


class Ports:
    """Основной xray (серверы групп и хаб) и передние процессы портов. Методы блокирующие, как у XrayCore:
    вызываются только в однопоточном пуле Controller._ops, изменения ядра строго по очереди."""

    def __init__(self, settings: Settings, post_event: PostEvent, on_changed: Callable[[], None]) -> None:
        """on_changed — ядро вошло в State.FAILED или вышло из него (меняется up), сменило порт хаба: маршрутизацию
        пересчитать. Из потока ядра."""
        self._post_event = post_event
        self._on_changed = on_changed
        self.secret = secrets.token_hex(16)   # UUID пользователей хаба: на сеанс приложения
        self.status = Status()
        self.errors: dict[int, str] = {}       # порт → почему его сервер не поднят
        self._front_errors: dict[int, str] = {}  # порт → почему передний процесс не открыл порт
        self.stats: dict[int, PortStats] = {}   # порт → трафик за интервал (событие ядра "stats")
        self._gen = itertools.count(1)
        self._ports: dict[int, _Port] = {}   # что передано ядру
        self._listen = loopback.HOST
        self._auth: tuple[str, str] | None = None  # Settings.port_auth
        self._app_users: dict[str, int] = {}  # пользователь хаба правила приложений → порт группы
        self._port_rules: list[xray_config.PortRule] = []  # правила без приложений для портов
        self._dirty = False                  # apply, set_app_users или set_port_rules не переданы ядру
        self.core, self._fronts = self._new_core(settings)

    def _new_core(self, s: Settings) -> tuple[XrayCore, Fronts]:
        return (XrayCore(s.xray_path, self._on_core, self.secret, s.loglevel, s.probe_url),
                Fronts(s.xray_path, self._on_front, s.loglevel))

    @property
    def hub_port(self) -> int:
        return self.core.hub_port

    def up(self, port: int) -> bool:
        """Сервер порта работает в ядре: ядро не в сбое, xray принял сервер или держит прежний. Для правил
        приложений: они идут в хаб, мимо переднего процесса."""
        return (self.status.state != State.FAILED and port in self._ports
                and (port not in self.errors or port in self.core.active))

    def route_up(self, g: Group) -> bool:
        """Трафик правил приложений можно слать в группу (её сервер работает)."""
        return bool(g.port and g.enabled and self.up(g.port))

    def group_up(self, g: Group) -> bool:
        """Порт группы работает: сервер в ядре и передний процесс открыл порт — на него можно слать запросы."""
        return self.route_up(g) and self._fronts.up(g.port)

    def error(self, port: int) -> str:
        """Почему порт не работает; пусто — нет ошибки."""
        return self._front_errors.get(port) or self.errors.get(port, "")

    def serving(self) -> dict[str, int]:
        """id сервера → порт, на котором ядро держит именно его (не прежний сервер порта, не принятый xray)
        и который слушает передний процесс."""
        live = self.core.live
        return {p.key[0]: port for port, p in self._ports.items()
                if live.get(port) is p.fragment and self._fronts.up(port)}

    def apply(self, want: dict[int, Server], listen: str, auth: tuple[str, str] | None = None) -> None:
        """Набор «порт → сервер», адрес прослушивания, логин и пароль портов; ядру — push."""
        for port in [p for p in self.errors if p not in want]:
            del self.errors[port]
        self._ports, errors = _plan(want, self._ports, self._gen)
        self.errors.update(errors)
        self._listen, self._auth = listen, auth
        self._dirty = True

    def set_app_users(self, users: dict[str, int]) -> None:
        """Пользователи хаба правил приложений → порт группы (Plan.app_rules). Ядру — push."""
        if users != self._app_users:
            self._app_users, self._dirty = dict(users), True

    def set_port_rules(self, rules: list[xray_config.PortRule]) -> None:
        """Правила без приложений для портов групп (plan.port_rule). Ядру — push."""
        if rules != self._port_rules:
            self._port_rules, self._dirty = list(rules), True

    def push(self) -> set[int]:
        """Порты и пользователи хаба → ядро, передние процессы — по портам. Возвращает порты, где ядро сменило сервер:
        их передние перезапущены (закрыты открытые соединения)."""
        switched = self._push_core() if self._dirty else set()
        self._push_fronts(switched)
        return switched

    def _push_core(self) -> set[int]:
        """Портов нет — ядро останавливается. Возвращает порты, где ядро сменило сервер."""
        self._dirty = False
        frags = {port: p.fragment for port, p in self._ports.items()}
        before = self.core.live
        if not frags:
            if self.status.state != State.STOPPED:
                self.core.stop()
            self.core.apply({}, {})
            self.errors.clear()
        else:
            self.core.apply(frags, {xray_config.port_user(p): p for p in frags} | self._app_users, self._port_rules)
            if self.status.state == State.STOPPED:
                self.core.start()
        self._post_event(Event.GROUPS)
        return {p for p, f in self.core.live.items() if p in before and before[p] is not f}

    def _push_fronts(self, switched: set[int]) -> None:
        """Передние процессы портов; switched — перезапустить."""
        for p in [p for p in self._front_errors if p not in self._ports]:
            del self._front_errors[p]
        loopback.use_port_auth(self._auth)
        self._fronts.apply({p: FrontSpec(self._listen, self.hub_port,
                                        loopback.user_id(self.secret, xray_config.port_user(p)), self._auth)
                           for p in self._ports})
        self._fronts.restart(switched)

    def restart(self, settings: Settings) -> None:
        """Новое ядро и передние процессы (путь к xray, loglevel, адрес проверки). Порты и пользователи хаба
        передаются заново: apply, set_app_users, set_port_rules."""
        self.core.stop()
        self._fronts.close()
        self._ports.clear()
        self._app_users, self._port_rules, self._dirty = {}, [], False
        self._front_errors.clear()
        self.core, self._fronts = self._new_core(settings)

    def close(self) -> None:
        self._fronts.close()
        self.core.stop()

    def _opened(self, errors: dict[int, str], data: dict) -> None:
        """Итог порта (CoreEvent.PORT, FRONT) → errors."""
        if data["ok"]:
            errors.pop(data["port"], None)
        else:
            errors[data["port"]] = data["error"]
        self._post_event(Event.GROUPS)

    def _on_core(self, kind: CoreEvent, data: dict) -> None:
        if kind == CoreEvent.STATE:
            was_failed = self.status.state == State.FAILED
            self.status = Status(data["state"], data["detail"])
            self._post_event(Event.CORE)
            if was_failed != (self.status.state == State.FAILED):
                self._on_changed()
        elif kind == CoreEvent.HUB:
            self._on_changed()
        elif kind == CoreEvent.LOG:
            self._post_event(Event.LOG, data["line"])
        elif kind == CoreEvent.STATS:
            self.stats = data["ports"]
            self._post_event(Event.STATS, data["ports"], data.get("sys", {}))
        elif kind == CoreEvent.PORT:
            self._opened(self.errors, data)

    def _on_front(self, kind: CoreEvent, data: dict) -> None:
        if kind == CoreEvent.LOG:
            self._post_event(Event.LOG, data["line"])
        elif kind == CoreEvent.FRONT:
            self._opened(self._front_errors, data)
