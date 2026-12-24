"""sing-box маршрутизации по приложениям (напрямую или через посредника с UAC): конфиг и план правил в процессе."""
from __future__ import annotations

import contextlib
import socket
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

from common import processes, winapi
from common.events import Event
from common.runtime import guard
from common.texts import T
from common.threads import ThreadPool
from engine import exes
from engine.routing.live import LiveRules
from engine.routing.plan import Plan
from engine.singbox import config as singbox_config
from engine.singbox.layout import RULES_DIR, Layout
from engine.singbox.program import ClashApi, ClashError
from engine.singbox.remote import RemoteRouter
from engine.singbox.router import BaseRouter, Router
from engine.status import CoreEvent, State, Status
from app.state.models import Settings

if TYPE_CHECKING:
    from app.controller import PostEvent

PROXIFIER = "Proxifier"
# Программы, которые тоже перехватывают трафик: Proxifier (раньше TUN, по приложениям) и программы со своим TUN.
_CONFLICTS = {"proxifier.exe": PROXIFIER, "happ.exe": "Happ", "hiddify.exe": "Hiddify", "hiddifycli.exe": "Hiddify"}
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
    """ready, pop_stopped, update — из пула Controller._ops (Routing.sync), block_network — из пула Updates. sing-box
    запускает и файлы правил пишет только свой однопоточный пул tun: запуск и UAC долгие."""

    def __init__(self, settings: Settings, config_path: Path, post_event: PostEvent,
                 on_declined: Callable[[], None]) -> None:
        """on_declined — запрос UAC отклонён или остался без ответа: маршрутизацию выключить."""
        self._post_event = post_event
        self._on_declined = on_declined
        self._config_path = config_path
        self.status = Status()
        self.conflicts: list[str] = []  # перехватчики, найденные при последнем запуске sing-box (_warn_conflicts)
        self._live = LiveRules(config_path.parent / RULES_DIR)
        self._ipv6: singbox_config.IPv6 | None = None  # _ipv6_mode без sing-box: с ним маршрут IPv6 задаёт сам TUN
        self.on_status: Callable[[Status], None] = lambda status: None  # каждое новое status (консоль обновления)
        self._problem = ""  # почему sing-box не запускается при включённой маршрутизации
        self._layout: Layout | None = None  # раскладка, с которой запущен sing-box (пул tun)
        self._stopped = False  # sing-box остановился или упал после прошлого pop_stopped
        self._pool = ThreadPool("tun", 1, post_event)
        self._router = self._new_router(settings.singbox_path)

    def _new_router(self, exe: str) -> BaseRouter:
        """TUN требует прав администратора: без них sing-box запускается через посредника с UAC,
        само приложение не перезапускается."""
        args = exe, self._config_path, self._on_router
        return Router(*args) if winapi.is_admin() else RemoteRouter(*args)

    @property
    def api(self) -> ClashApi | None:
        return self._router.api

    def ready(self, s: Settings) -> bool:
        """sing-box нужен и запустится; иначе причина — в status после update."""
        self._problem = ""
        if s.routing_enabled:
            ok, msg = exes.check_singbox(s.singbox_path)
            self._problem = "" if ok else msg
        return s.routing_enabled and not self._problem

    def pop_stopped(self) -> bool:
        """sing-box останавливался или падал после прошлого вызова: следующему плану нужна новая раскладка."""
        stopped, self._stopped = self._stopped, False
        return stopped

    def update(self, s: Settings, plan: Plan | None, switched: set[str] | None = None) -> None:
        """План → sing-box; None — sing-box останавливается. switched — группы, где ядро сменило сервер: соединения
        правил, ведущих туда, закрываются."""
        config = None
        if not s.routing_enabled and self.conflicts:
            self.conflicts = []
            self._post_event(Event.TUN)
        if plan:
            protect = sorted({Path(p).name for p in (s.xray_path, s.singbox_path, exes.exe_name(exes.XRAY),
                                                      exes.exe_name(exes.SINGBOX)) if p})
            if not self._ipv6 or self.status.state in (State.STOPPED, State.FAILED):
                self._ipv6 = _ipv6_mode()
            config = singbox_config.config(plan.layout, protect, s.clash_api_port, s.clash_api_secret, s.loglevel,
                                           self._ipv6)
            if self.status.state == State.STOPPED:
                self._warn_conflicts(s.singbox_path)
        self._pool.submit(self._apply, config, plan, self._problem, set(switched or ()), s.revive_udp)

    @contextlib.contextmanager
    def _rules_errors(self) -> Iterator[None]:
        """Правила не записаны или sing-box их не принял — событие error."""
        try:
            yield
        except (OSError, ClashError) as e:
            self._post_event(Event.ERROR, T.singbox.rules_failed.format(error=e))

    def _apply(self, config: dict | None, plan: Plan | None, problem: str, switched: set[str], revive: bool) -> None:
        """Новая раскладка — файлы правил до запуска sing-box; selector выставляет _select по запуску."""
        with self._rules_errors():
            self._live.revive(revive)
            if plan and plan.layout != self._layout:
                self._live.restart(plan)
                self._layout = plan.layout
            asked = not self._router.declined  # после отказа UAC не спросит
            self._router.apply(config)
            if asked and self._router.declined:   # отказ — в этом apply
                self._on_declined()
            elif plan:
                self._live.apply(plan, self.api, switched)
            else:
                self._layout = None
        if problem:
            self._set_status(Status(State.FAILED, problem))

    def set_known(self, names: list[str] | None) -> None:
        """Известные программы (имена exe): остальным вместо «Все остальные» — отказ; None — известна любая (отказ
        неизвестным выключен). Сеансы отказа UDP ставших известными закрываются (LiveRules.known)."""
        self._pool.submit(self._set_known, names)

    def _set_known(self, names: list[str] | None) -> None:
        with self._rules_errors():
            self._live.known(names, self.api)

    def _select(self) -> None:
        if api := self.api:
            with self._rules_errors():
                self._live.select(api)

    def replace(self, exe: str) -> None:
        """Другой sing-box: старый останавливается, конфиг получит следующий update."""
        self._pool.submit(self._replace, exe)

    def _replace(self, exe: str) -> None:
        self._router.close()
        self._router = self._new_router(exe)

    def allow_uac(self) -> None:
        """Снова разрешить запрос UAC, если прежний был отклонён."""
        self._router.declined = False

    def block_network(self, cores: list[str]) -> guard.Guard | None:
        """Заблокировать сеть на время обновления, кроме cores (exe ядер). Здесь, потому что права администратора есть
        только у _router. None — sing-box не работает, защищать нечего; OSError — не вышло."""
        if self.status.state != State.RUNNING:
            return None
        return guard.prepare(self._router.start_guard, cores)

    def close(self) -> None:
        """sing-box останавливается обязательно: иначе остаются TUN и изменённые маршруты."""
        self._pool.close()
        self._router.close()

    def _set_status(self, status: Status) -> None:
        self.status = status
        self.on_status(status)
        self._post_event(Event.TUN)

    def _on_router(self, kind: CoreEvent, data: dict) -> None:
        if kind == CoreEvent.STATE:
            self._set_status(Status(data["state"], data["detail"]))
            if data["state"] == State.RUNNING:
                self._pool.submit(self._select)
            self._stopped = self._stopped or data["state"] in (State.STOPPED, State.FAILED)
        elif kind == CoreEvent.LOG:
            self._post_event(Event.LOG, data["line"])

    def _warn_conflicts(self, singbox_path: str) -> None:
        """Перехватчики трафика → conflicts; найдены — короткое предупреждение, как настроить — рамка на странице
        «Правила»."""
        own = Path(singbox_path).resolve()
        found = set()
        for name, path in processes.running():
            if name.lower() in _CONFLICTS:
                found.add(_CONFLICTS[name.lower()])
            elif name.lower() in (f"{exes.SINGBOX}.exe", exes.SINGBOX) and (not path or Path(path).resolve() != own):
                found.add(path or name)  # проверка — пока свой sing-box не запущен; путь чужого с правами не прочитать
        self.conflicts = sorted(found)
        if found:
            self._post_event(Event.ERROR, T.singbox.conflicts.format(names=", ".join(self.conflicts)))
        self._post_event(Event.TUN)
