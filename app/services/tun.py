"""sing-box маршрутизации по приложениям (напрямую или через посредника с UAC): конфиг и план правил в процессе."""
from __future__ import annotations

import socket
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from common import processes, winapi
from common.events import Event
from common.texts import T
from common.threads import ThreadPool
from engine import exes
from engine.routing.live import ANY_PROCESS, LiveRules
from engine.routing.plan import Plan
from engine.singbox import config as singbox_config
from engine.singbox import rules as singbox_rules
from engine.singbox.host import RemoteRouter
from engine.singbox.layout import RULES_DIR, Layout
from engine.singbox.program import ClashApi, ClashError
from engine.singbox.router import Router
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
    """ready, pop_stopped, update — из пула Controller._ops (Routing.sync); router и файлы правил трогает только
    свой однопоточный пул tun: запуск sing-box и UAC долгие."""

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
        self._problem = ""  # почему sing-box не запускается при включённой маршрутизации
        self._layout: Layout | None = None  # раскладка, с которой запущен sing-box (пул tun)
        self._stopped = False  # sing-box остановился или упал после прошлого pop_stopped
        self._known: set[str] | None = None  # последние известные программы (set_known); None — любая
        self._pool = ThreadPool("tun", 1, post_event)
        self._router = self._new_router(settings.singbox_path)

    def _new_router(self, exe: str) -> Router | RemoteRouter:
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

    def update(self, s: Settings, plan: Plan | None, switched: set[int] | None = None) -> None:
        """План → sing-box; None — sing-box останавливается. switched — порты, где ядро сменило сервер: соединения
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

    def _apply(self, config: dict | None, plan: Plan | None, problem: str, switched: set[int], revive: bool) -> None:
        """Новая раскладка — файлы правил до запуска sing-box; selector выставляет _select по запуску."""
        try:
            self._live.revive(revive)
            if plan and plan.layout != self._layout:
                self._live.restart(plan)
                self._layout = plan.layout
            asked = isinstance(self._router, RemoteRouter) and not self._router.declined  # после отказа UAC не спросит
            self._router.apply(config)
            if asked and self._router.declined:   # отказ — в этом apply
                self._on_declined()
            elif plan:
                self._live.apply(plan, self.api, switched)
            else:
                self._layout = None
        except (OSError, ClashError) as e:
            self._post_event(Event.ERROR, T.singbox.rules_failed.format(error=e))
        if problem:
            self.status = Status(State.FAILED, problem)
            self._post_event(Event.TUN)

    def set_known(self, names: list[str] | None) -> None:
        """Известные программы (имена exe): остальным вместо «Все остальные» — отказ; None — известна любая (отказ
        неизвестным выключен). Из одного потока (Children, под его блокировкой). Сеансы отказа UDP ставших
        известными закрываются (LiveRules.known)."""
        conds = ANY_PROCESS if names is None else [singbox_rules.names_rule(names)] if names else []
        new = None if names is None else set(names)
        if new is None:
            added = None  # отказ выключен: закрыть все сеансы отказа
        elif self._known is None:
            added = set()  # только что включён: закрывать нечего
        else:
            added = new - self._known
        self._known = new
        self._pool.submit(self._set_known, conds, added)

    def _set_known(self, conds: list[dict], added: set[str] | None) -> None:
        try:
            self._live.known(conds, self.api, added)
        except (OSError, ClashError) as e:
            self._post_event(Event.ERROR, T.singbox.rules_failed.format(error=e))

    def _select(self) -> None:
        if api := self.api:
            try:
                self._live.select(api)
            except ClashError as e:
                self._post_event(Event.ERROR, T.singbox.rules_failed.format(error=e))

    def replace(self, exe: str) -> None:
        """Другой sing-box: старый останавливается, конфиг получит следующий update."""
        self._pool.submit(self._replace, exe)

    def _replace(self, exe: str) -> None:
        self._router.close()
        self._router = self._new_router(exe)

    def allow_uac(self) -> None:
        """Снова разрешить запрос UAC, если прежний был отклонён."""
        if isinstance(self._router, RemoteRouter):
            self._router.declined = False

    def close(self) -> None:
        """sing-box останавливается обязательно: иначе остаются TUN и изменённые маршруты."""
        self._pool.close()
        self._router.close()

    def _on_router(self, kind: CoreEvent, data: dict) -> None:
        if kind == CoreEvent.STATE:
            self.status = Status(data["state"], data["detail"])
            if data["state"] == State.RUNNING:
                self._pool.submit(self._select)
            self._stopped = self._stopped or data["state"] in (State.STOPPED, State.FAILED)
            self._post_event(Event.TUN)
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
