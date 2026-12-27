"""Роутер sing-box маршрутизации по приложениям (напрямую или через посредника с UAC): конфиг и правила."""
from __future__ import annotations

import socket
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from common import processes, winapi
from common.events import Event
from common.runtime import guard
from common.texts import T
from common.threads import ThreadPool
from engine import exes
from engine.singbox import config as singbox_config
from engine.singbox.remote import RemoteRouter
from engine.singbox.router import BaseRouter, Router
from engine.status import CoreEvent, State, Status
from app.state.models import Settings

if TYPE_CHECKING:
    from app.controller import PostEvent

PROXIFIER = "Proxifier"
# Программы, которые тоже перехватывают трафик: Proxifier (раньше TUN, по приложениям) и программы со своим TUN.
_CONFLICTS = {"proxifier.exe": PROXIFIER, "happ.exe": "Happ", "hiddify.exe": "Hiddify", "hiddifycli.exe": "Hiddify",
              "sing-box.exe": "sing-box", "sing-box": "sing-box"}
_IPV6_PROBE = "2001:4860:4860::8888"  # любой глобальный адрес IPv6: к нему только выбирается маршрут


def _ipv6_mode() -> singbox_config.IPv6:
    """IPv6 для TUN: маршрут в интернет — UDP connect к глобальному адресу (connect у UDP пакетов
    не шлёт); стек — bind на ::1."""
    v6 = singbox_config.IPv6
    probes = ((v6.ROUTE, "connect", (_IPV6_PROBE, 53)), (v6.LOCAL, "bind", ("::1", 0)))
    for mode, op, addr in probes:
        try:
            with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as s:
                getattr(s, op)(addr)
            return mode
        except OSError:
            pass
    return singbox_config.IPv6.OFF


class Tun:
    """ready, update — из пула Controller._ops (Routing.sync), block_network — из пула Updates, ask — из пула conns.
    Роутер запускает и правила ему передаёт только свой однопоточный пул tun: запуск и UAC долгие."""

    def __init__(self, exe: str, config_path: Path, post_event: PostEvent, on_declined: Callable[[], None]) -> None:
        """exe — sb-router. on_declined — запрос UAC отклонён или остался без ответа: маршрутизацию выключить."""
        self._post_event = post_event
        self._on_declined = on_declined
        self.exe = exe
        self.status = Status()
        self.conflicts: list[str] = []  # перехватчики, найденные при последнем запуске sing-box (_warn_conflicts)
        self._ipv6: singbox_config.IPv6 | None = None  # _ipv6_mode без sing-box: с ним маршрут IPv6 задаёт сам TUN
        self.on_status: Callable[[Status], None] = lambda status: None  # каждое новое status (консоль обновления)
        self._warned = False  # о сбое уже сообщено; снова — после работы sing-box или включения маршрутизации
        self._problem = ""  # почему sing-box не запускается при включённой маршрутизации
        self._pool = ThreadPool("tun", 1, post_event)
        # TUN требует прав администратора: без них роутер запускается через посредника с UAC, само приложение
        # не перезапускается
        router = Router if winapi.is_admin() else RemoteRouter
        self._router: BaseRouter = router(exe, config_path, self._on_router)

    @property
    def running(self) -> bool:
        """Роутер работает: ask доступен."""
        return self._router.running

    def ask(self, command: dict) -> dict:
        """Команда роутеру (docs/router.md) и его ответ. RouterError — не выполнена."""
        return self._router.ask(command)

    def ready(self, s: Settings) -> bool:
        """Роутер нужен и есть; иначе причина — в status после update."""
        self._problem = exes.router_missing(self.exe) if s.routing_enabled else ""
        return s.routing_enabled and not self._problem

    def update(self, s: Settings, state: dict | None) -> None:
        """Правила (engine.routing.plan.router_state) → роутер; None — он останавливается."""
        config = None
        if not s.routing_enabled and self.conflicts:
            self.conflicts = []
            self._post_event(Event.TUN)
        if state:
            if not self._ipv6 or self.status.state in (State.STOPPED, State.FAILED):
                self._ipv6 = _ipv6_mode()
            config = singbox_config.config(s.loglevel, self._ipv6)
            if self.status.state == State.STOPPED:
                self._warn_conflicts()
        self._pool.submit(self._apply, config, state, self._problem)

    def _apply(self, config: dict | None, state: dict | None, problem: str) -> None:
        asked = not self._router.declined  # после отказа UAC не спросит
        self._router.apply(config, state)
        if asked and self._router.declined:   # отказ — в этом apply
            self._on_declined()
        if problem:
            self._set_status(Status(State.FAILED, problem))

    def allow_uac(self) -> None:
        """Маршрутизацию включили: снова разрешить запрос UAC, если прежний был отклонён, и сообщить о новом сбое."""
        self._router.declined = False
        self._warned = False

    def block_network(self, cores: list[str]) -> guard.Guard | None:
        """Заблокировать сеть на время обновления, кроме cores (exe ядер). Здесь, потому что права администратора есть
        только у _router. None — sing-box не работает, защищать нечего; OSError — не вышло."""
        if self.status.state != State.RUNNING:
            return None
        return guard.prepare(self._router.start_guard, cores)

    def close(self) -> None:
        """Роутер останавливается обязательно: иначе остаются TUN и изменённые маршруты."""
        self._pool.close()
        self._router.close()

    def _set_status(self, status: Status) -> None:
        self.status = status
        self.on_status(status)
        self._post_event(Event.TUN)

    def _on_router(self, kind: CoreEvent, data: dict) -> None:
        if kind == CoreEvent.STATE:
            self._set_status(Status(data["state"], data["detail"], data.get("retry", 0)))
            self._warn_failed()
        elif kind == CoreEvent.REJECTED:
            self._post_event(Event.ERROR, T.singbox.rules_failed.format(error=data["error"]))
        elif kind == CoreEvent.LOG:
            self._post_event(Event.LOG, data["line"])

    def _warn_failed(self) -> None:
        """Тост о сбое sing-box — один на серию повторных попыток."""
        if self.status.state in (State.RUNNING, State.STOPPED):
            self._warned = False
        elif self.status.state == State.FAILED and not self._warned:
            self._warned = True
            self._post_event(Event.ERROR, T.tun.failed_toast.format(error="\n".join(self.status.reason)))

    def _warn_conflicts(self) -> None:
        """Перехватчики трафика → conflicts; найдены — короткое предупреждение, как настроить — рамка на странице
        «Правила»."""
        names = {name.lower() for name, _ in processes.running()}
        self.conflicts = sorted({title for name, title in _CONFLICTS.items() if name in names})
        if self.conflicts:
            self._post_event(Event.ERROR, T.singbox.conflicts.format(names=", ".join(self.conflicts)))
        self._post_event(Event.TUN)
