"""Маршрутизация по приложениям: sing-box (напрямую или через посредника с UAC) и его конфиг."""
from __future__ import annotations

import socket
from pathlib import Path
from typing import TYPE_CHECKING

from common import processes, winapi
from common.threads import ThreadPool
from engine import exes
from engine.routing import plan as routing
from engine.routing.live import LiveRules
from engine.routing.plan import Plan, Planner, Route
from engine.singbox import config as singbox_config
from engine.singbox.host import RemoteRouter
from engine.singbox.layout import RULES_DIR, Layout
from engine.singbox.program import ClashApi, ClashError
from engine.singbox.router import Router
from engine.status import State, Status
from engine.xray.config import Fragment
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
    """План правил считается в пуле Controller._ops (цели правил зависят от поднятых портов, хаб xray — от плана),
    router и файлы правил трогает только свой однопоточный пул tun: запуск sing-box и UAC долгие."""

    def __init__(self, settings: Settings, config_path: Path, post_event: PostEvent) -> None:
        self._post_event = post_event
        self._config_path = config_path
        self.status = Status()
        self.conflicts: list[str] = []  # перехватчики, найденные при последнем запуске sing-box (_warn_conflicts)
        self.targets: dict[str, int | str] = {}  # id правила → цель в применённом плане (порт, DIRECT, BLOCK)
        self._planner = Planner()  # пул ops
        self._live = LiveRules(config_path.parent / RULES_DIR)
        self._ipv6: singbox_config.IPv6 | None = None  # _ipv6_mode без sing-box: с ним маршрут IPv6 задаёт сам TUN
        self._problem = ""  # почему sing-box не запускается при включённой маршрутизации
        self._layout: Layout | None = None  # раскладка, с которой запущен sing-box (пул tun)
        self._stopped = False  # sing-box остановился или упал: следующий plan — новая раскладка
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

    def plan(self, s: Settings, routes: list[Route], default: Route) -> Plan | None:
        """Раскладка и слоты правил; default — «Все остальные». None — sing-box не нужен или не запустится.
        После остановки sing-box — новая раскладка: выбор selector из cache.db прежнего запуска не подхватится."""
        self._problem = ""
        if s.routing_enabled:
            ok, msg = exes.check_singbox(s.singbox_path)
            self._problem = "" if ok else msg
        if not s.routing_enabled or self._problem or self._stopped:
            self._stopped = False
            self._planner.new_layout()
        if not s.routing_enabled or self._problem:
            return None
        return self._planner.plan(routes, default)

    @staticmethod
    def hub(plan: Plan | None) -> Fragment | None:
        return routing.hub(plan) if plan else None

    def move_hub(self) -> None:
        """Порт хаба занят другой программой: следующий plan — с другим."""
        self._planner.new_layout(hub_port=True)

    def update(self, s: Settings, plan: Plan | None) -> None:
        """План → sing-box; None — sing-box останавливается."""
        config = None
        if not s.routing_enabled and self.conflicts:
            self.conflicts = []
            self._post_event("tun")
        if plan:
            protect = sorted({Path(p).name for p in (s.xray_path, s.singbox_path, exes.exe_name("xray"),
                                                      exes.exe_name("sing-box")) if p})
            if not self._ipv6 or self.status.state in (State.STOPPED, State.FAILED):
                self._ipv6 = _ipv6_mode()
            config = singbox_config.config(plan.layout, protect, s.clash_api_port, s.clash_api_secret, s.loglevel,
                                     self._ipv6)
            self.targets = {e.rule_id: e.target for e in plan.entries.values()}
            if self.status.state == State.STOPPED:
                self._warn_conflicts(s.singbox_path)
        self._pool.submit(self._apply, config, plan, self._problem, s.reconnect)

    def _apply(self, config: dict | None, plan: Plan | None, problem: str, reconnect: str) -> None:
        """Новая раскладка — файлы правил до запуска sing-box; selector выставляет _select по запуску."""
        try:
            if plan and plan.layout != self._layout:
                self._live.restart(plan)
                self._layout = plan.layout
            self._router.apply(config)
            if plan:
                self._live.apply(plan, self.api, reconnect)
            else:
                self._layout = None
        except (OSError, ClashError) as e:
            self._post_event("error", f"Правила sing-box не применены: {e}")
        if problem:
            self.status = Status(State.FAILED, problem)
            self._post_event("tun")

    def _select(self) -> None:
        if api := self.api:
            try:
                self._live.select(api)
            except ClashError as e:
                self._post_event("error", f"Правила sing-box не применены: {e}")

    def rule_of(self, chains: list[str]) -> str:
        """id правила соединения по chains Clash API; '' — не правило."""
        e = plan.entry_of(chains) if (plan := self._planner.current) else None
        return e.rule_id if e else ""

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

    def _on_router(self, kind: str, data: dict) -> None:
        if kind == "state":
            self.status = Status(data["state"], data["detail"])
            if data["state"] == State.RUNNING:
                self._pool.submit(self._select)
            self._stopped = self._stopped or data["state"] in (State.STOPPED, State.FAILED)
            self._post_event("tun")
        elif kind == "log":
            self._post_event("log", data["line"])

    def _warn_conflicts(self, singbox_path: str) -> None:
        """Перехватчики трафика → conflicts; найдены — короткое предупреждение, как настроить — рамка на странице
        «Правила»."""
        own = Path(singbox_path).resolve()
        found = set()
        for name, path in processes.running():
            if name.lower() in _CONFLICTS:
                found.add(_CONFLICTS[name.lower()])
            elif name.lower() in ("sing-box.exe", "sing-box") and (not path or Path(path).resolve() != own):
                found.add(path or name)  # проверка — пока свой sing-box не запущен; путь чужого с правами не прочитать
        self.conflicts = sorted(found)
        if found:
            self._post_event("error", "Запущены программы, которые тоже перехватывают трафик: "
                             + ", ".join(self.conflicts) + ". Правила XrayHub действуют не для всех приложений — как настроить, на странице «Правила».")
        self._post_event("tun")
