"""Группы в ядре: серверы включённых групп → фрагменты основного xray, порты групп → передние процессы; состояние
ядра, групп и портов. Порт у группы необязателен: правила приложений идут в хаб мимо него."""
from __future__ import annotations

import contextlib
import itertools
import secrets
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, Iterator

from common import loopback
from common.events import Event
from common.parser.models import Server
from common.texts import T
from engine import exes
from engine.routing.plan import HubGroup
from engine.status import CoreEvent, GroupStats, State, Status
from engine.xray import config as xray_config
from engine.xray.core import XrayCore
from engine.xray.front import Fronts
from engine.xray.probe import hub_answers
from app.state.models import Group, Settings

if TYPE_CHECKING:
    from app.controller import PostEvent


@dataclass(frozen=True)
class _Loaded:
    key: tuple[str, str]   # (server_id, digest): при том же ключе фрагмент не пересоздаётся
    fragment: xray_config.Fragment


def _plan(want: dict[str, Server], prev: dict[str, _Loaded],
          gen: Iterator[int]) -> tuple[dict[str, _Loaded], dict[str, str]]:
    """Фрагменты групп и ошибки по id групп. Неизменённая группа получает прежний фрагмент:
    с новым gen ядро увидело бы новые теги и переключило группу заново."""
    loaded, errors = {}, {}
    for group, srv in want.items():
        key = (srv.id, xray_config.digest(srv))
        if (p := prev.get(group)) and p.key == key:
            loaded[group] = p
            continue
        try:
            loaded[group] = _Loaded(key, xray_config.fragment(srv, group, next(gen)))
        except (ValueError, KeyError, TypeError) as e:
            errors[group] = T.xray.unsupported.format(error=e)
    return loaded, errors


class Ports:
    """Основной xray (серверы групп и хаб) и передние процессы портов. Методы, меняющие ядро, —
    блокирующие, как у XrayCore: только в однопоточном пуле Controller._ops, строго по очереди. open — из любого
    фонового потока."""

    def __init__(self, settings: Settings, post_event: PostEvent, on_changed: Callable[[], None],
                 on_stats: Callable[[dict[str, GroupStats]], None]) -> None:
        """on_changed — ядро вошло в State.FAILED или вышло из него (меняется up), сменило порт хаба: маршрутизацию
        пересчитать; on_stats — трафик групп за интервал. Оба — из потока ядра."""
        self._post_event = post_event
        self._on_changed, self._on_stats = on_changed, on_stats
        self.secret = secrets.token_hex(16)   # UUID пользователей хаба: на сеанс приложения
        self.status = Status()
        self.errors: dict[str, str] = {}       # id группы → почему её сервер не поднят
        self._front_errors: dict[int, str] = {}  # порт → почему передний процесс не открыл порт
        self.stats: dict[str, GroupStats] = {}  # id группы → трафик за интервал (событие ядра "stats")
        self._gen = itertools.count(1)
        self._loaded: dict[str, _Loaded] = {}  # id группы → что передано ядру
        self._ports: dict[int, str] = {}     # порт → id группы: у каких групп он есть
        self._titles: dict[str, str] = {}     # id группы → имя, для лога
        self._listen = loopback.HOST
        self._auth: tuple[str, str] | None = None  # Settings.port_auth
        self._port_rules: list[xray_config.PortRule] = []  # правила без приложений для портов
        self._dirty = False                  # apply или set_port_rules не переданы ядру
        self.xray = settings.xray_path       # какой xray запускается; выбирает restart: `version` — не из потока GUI
        self.core, self._fronts = self._new_core(settings)

    def _new_core(self, s: Settings) -> tuple[XrayCore, Fronts]:
        return (XrayCore(self.xray, self._on_core, self.secret, s.loglevel, s.probe_url),
                Fronts(self.xray, self._on_front, s.loglevel))

    @property
    def hub_port(self) -> int:
        return self.core.hub_port

    def route_up(self, g: Group) -> bool:
        """Трафик правил приложений можно слать в группу: ядро не в сбое, xray принял её сервер или держит прежний.
        Порт не нужен: они идут в хаб."""
        return (g.enabled and self.status.state != State.FAILED and g.id in self._loaded
                and (g.id not in self.errors or g.id in self.core.active))

    def group_up(self, g: Group) -> bool:
        """Группа работает: сервер в ядре и, если у группы есть порт, передний процесс его открыл."""
        return self.route_up(g) and (not g.port or self._fronts.up(g.port))

    def holds(self, port: int) -> bool:
        """Порт слушает передний процесс."""
        return self._fronts.up(port)

    @contextlib.contextmanager
    def open(self, g: Group) -> Iterator[int]:
        """Порт для запросов программы через работающую группу (group_up): её порт, у группы без порта — временный
        передний процесс до конца with. OSError — не открылся."""
        if g.port:
            yield g.port
            return
        with self._fronts.temporary(self._spec(g.id, loopback.HOST)) as port:
            yield port

    def answers(self, g: Group, url: str, slow: tuple[float, Callable[[], None]] | None = None) -> bool:
        """Отвечает ли сервер работающей группы: запрос в хаб под пользователем правил приложений — правила портов
        (set_port_rules) его не касаются. Ждёт до 6 с; slow — см. hub_answers."""
        return hub_answers(url, self.hub_port, loopback.user_id(self.secret, xray_config.app_user(g.id)), slow=slow)

    def _spec(self, group: str, listen: str) -> xray_config.FrontSpec:
        return xray_config.FrontSpec(listen, self.hub_port,
                                     loopback.user_id(self.secret, xray_config.port_user(group)), self._auth)

    def error(self, g: Group) -> str:
        """Почему группа или её порт не работает; пусто — нет ошибки."""
        return self._front_errors.get(g.port) or self.errors.get(g.id, "")

    def serving(self) -> dict[str, int]:
        """id сервера → порт, на котором ядро держит именно его (не прежний сервер группы, не принятый xray)
        и который слушает передний процесс."""
        held = self.held()
        return {held[group]: port for port, group in self._ports.items() if group in held and self._fronts.up(port)}

    def held(self) -> dict[str, str]:
        """id группы → id сервера, если ядро держит именно его, а не прежний."""
        live = self.core.live
        return {g: p.key[0] for g, p in dict(self._loaded).items() if live.get(g) is p.fragment}

    def apply(self, want: list[tuple[Group, Server]], listen: str, auth: tuple[str, str] | None = None) -> None:
        """Включённые группы и их рабочие серверы, адрес прослушивания, логин и пароль портов; ядру — push."""
        servers = {g.id: srv for g, srv in want}
        for group in [x for x in self.errors if x not in servers]:
            del self.errors[group]
        self._loaded, errors = _plan(servers, self._loaded, self._gen)
        self.errors.update(errors)
        self._ports = {g.port: g.id for g, _ in want if g.port and g.id in self._loaded}
        self._titles = {g.id: g.name for g, _ in want}
        self._listen, self._auth = listen, auth
        self._dirty = True

    def hub_groups(self) -> dict[str, HubGroup]:
        """Группы для роутера по id: пользователь хаба и rev — gen сервера, который держит ядро."""
        live = self.core.live
        return {g: HubGroup(loopback.user_id(self.secret, xray_config.app_user(g)), live.get(g, p.fragment).gen,
                            self._titles.get(g, ""))
                for g, p in self._loaded.items()}

    def set_port_rules(self, rules: list[xray_config.PortRule]) -> None:
        """Правила без приложений для портов групп (plan.port_rule). Ядру — push."""
        if rules != self._port_rules:
            self._port_rules, self._dirty = list(rules), True

    def push(self) -> None:
        """Группы и пользователи хаба → ядро, передние процессы — по портам; где ядро сменило сервер, передний
        перезапускается (закрыты открытые соединения)."""
        self._push_fronts(self._push_core() if self._dirty else set())

    def _push_core(self) -> set[str]:
        """Групп нет — ядро останавливается. Возвращает группы, где ядро сменило сервер."""
        self._dirty = False
        frags = {group: p.fragment for group, p in self._loaded.items()}
        before = self.core.live
        if not frags:
            if self.status.state != State.STOPPED:
                self.core.stop()
            self.core.apply({}, {})
            self.errors.clear()
        else:
            users = {user(g): g for g in frags for user in (xray_config.port_user, xray_config.app_user)}
            self.core.apply(frags, users, self._port_rules)
            if self.status.state == State.STOPPED:
                self.core.start()
        self._post_event(Event.GROUPS)
        return {g for g, f in self.core.live.items() if g in before and before[g] is not f}

    def _push_fronts(self, switched: set[str]) -> None:
        """Передние процессы портов; у групп switched — перезапустить."""
        for p in [p for p in self._front_errors if p not in self._ports]:
            del self._front_errors[p]
        loopback.use_port_auth(self._auth)
        self._fronts.apply({p: self._spec(group, self._listen) for p, group in self._ports.items()})
        self._fronts.restart({p for p, group in self._ports.items() if group in switched})

    def restart(self, settings: Settings) -> None:
        """Новое ядро и передние процессы (путь к xray, loglevel, адрес проверки). Вместо старого xray — встроенный,
        с тостом (exes.pick_xray). Группы и пользователи хаба передаются заново: apply, set_port_rules."""
        xray = exes.pick_xray(settings.xray_path)
        if xray.exe != settings.xray_path:
            self._post_event(Event.ERROR, xray.note)
        self.core.stop()
        self._fronts.close()
        self._loaded, self._ports = {}, {}
        self._port_rules, self._dirty = [], False
        self._front_errors.clear()
        self.xray = xray.exe
        self.core, self._fronts = self._new_core(settings)

    def close(self) -> None:
        self._fronts.close()
        self.core.stop()

    def _opened[K](self, errors: dict[K, str], key: K, data: dict) -> None:
        """Итог группы или порта (CoreEvent.SERVER, FRONT) → errors."""
        if data["ok"]:
            errors.pop(key, None)
        else:
            errors[key] = data["error"]
        self._post_event(Event.GROUPS)

    def _on_core(self, kind: CoreEvent, data: dict) -> None:
        if kind == CoreEvent.STATE:
            was_failed = self.status.state == State.FAILED
            self.status = Status(**data)
            self._post_event(Event.CORE)
            if was_failed != (self.status.state == State.FAILED):
                self._on_changed()
        elif kind == CoreEvent.HUB:
            self._on_changed()
        elif kind == CoreEvent.LOG:
            self._post_event(Event.LOG, data["line"])
        elif kind == CoreEvent.STATS:
            self.stats = data["groups"]
            self._on_stats(self.stats)
            self._post_event(Event.STATS, data["groups"], data.get("sys", {}))
        elif kind == CoreEvent.SERVER:
            group = data["group"]
            if not data["ok"]:
                self._post_event(Event.LOG, T.xray.server_rejected_log.format(name=self._titles.get(group, group),
                                                                              error=data["detail"]))
            self._opened(self.errors, group, data)

    def _on_front(self, kind: CoreEvent, data: dict) -> None:
        if kind == CoreEvent.LOG:
            self._post_event(Event.LOG, data["line"])
        elif kind == CoreEvent.FRONT:
            self._opened(self._front_errors, data["port"], data)
