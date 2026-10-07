"""Маршрутизация по приложениям: sing-box (напрямую или через посредника с UAC) и его конфиг."""
from __future__ import annotations

import socket
from pathlib import Path
from typing import TYPE_CHECKING

from common import processes, winapi
from common.runtime import exes
from common.runtime.singbox import ClashApi
from common.threads import ThreadPool
from engine import singconf
from engine.core import State, Status
from engine.router import Router
from engine.tunhost import RemoteRouter
from app.state.models import Settings

if TYPE_CHECKING:
    from app.controller import Emit

PROXIFIER = "Proxifier"
# Программы, которые тоже перехватывают трафик: Proxifier (раньше TUN, по приложениям) и программы со своим TUN.
_CONFLICTS = {"proxifier.exe": PROXIFIER, "happ.exe": "Happ", "hiddify.exe": "Hiddify", "hiddifycli.exe": "Hiddify"}
_IPV6_PROBE = "2001:4860:4860::8888"  # любой глобальный адрес IPv6: к нему только выбирается маршрут


def _ipv6_mode() -> str:
    """IPv6 для TUN (singconf.IPV6_*): маршрут в интернет — UDP connect к глобальному адресу (connect у UDP пакетов
    не шлёт); стек — bind на ::1."""
    probes = ((singconf.IPV6_ROUTE, "connect", (_IPV6_PROBE, 53)), (singconf.IPV6_LOCAL, "bind", ("::1", 0)))
    for mode, op, addr in probes:
        try:
            with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as s:
                getattr(s, op)(addr)
            return mode
        except OSError:
            pass
    return singconf.IPV6_OFF


class Tun:
    """Конфиг считается в update — в пуле Controller._ops (цели правил зависят от поднятых портов),
    router трогает только свой однопоточный пул tun: запуск sing-box и UAC долгие."""

    def __init__(self, settings: Settings, config_path: Path, emit: Emit) -> None:
        self._emit = emit
        self._config_path = config_path
        self.status = Status()
        self.conflicts: list[str] = []  # перехватчики, найденные при последнем запуске sing-box (_warn_conflicts)
        self.targets: dict[str, int | str] = {}  # id правила → цель в текущем конфиге sing-box (порт, DIRECT, BLOCK)
        self._ipv6 = ""  # _ipv6_mode без sing-box: с ним маршрут IPv6 задаёт сам TUN
        self._pool = ThreadPool("tun", 1, emit)
        self._router = self._new_router(settings.singbox_path)

    def _new_router(self, exe: str) -> Router | RemoteRouter:
        """TUN требует прав администратора: без них sing-box запускается через посредника с UAC,
        само приложение не перезапускается."""
        args = exe, self._config_path, self._on_router
        return Router(*args) if winapi.is_admin() else RemoteRouter(*args, spawn=exes.spawn_helper)

    @property
    def api(self) -> ClashApi | None:
        return self._router.api

    def update(self, s: Settings, routes: list[singconf.Route], default: singconf.Route, hosts: list[str]) -> None:
        """Правила → конфиг sing-box; default — «Все остальные»: его цель и id, условия не учитываются; hosts — адреса
        серверов xray (резолвятся напрямую). Маршрутизация выключена — sing-box останавливается."""
        config, problem = None, ""
        if not s.routing_enabled and self.conflicts:
            self.conflicts = []
            self._emit("tun")
        if s.routing_enabled:
            ok, msg = exes.check_singbox(s.singbox_path)
            problem = "" if ok else msg
        if s.routing_enabled and not problem:
            protect = sorted({Path(p).name for p in (s.xray_path, s.singbox_path, exes.exe_name("xray"),
                                                      exes.exe_name("sing-box")) if p})
            if not self._ipv6 or self.status.state in (State.STOPPED, State.FAILED):
                self._ipv6 = _ipv6_mode()
            config = singconf.config(routes, default.target, protect, s.clash_api_port, s.clash_api_secret,
                                     s.loglevel, self._ipv6, default.id, hosts)
            self.targets = {r.id: r.target for r in [*routes, default]}
            if self.status.state == State.STOPPED:
                self._warn_conflicts(s.singbox_path)
        self._pool.submit(self._apply, config, problem)

    def _apply(self, config: dict | None, problem: str) -> None:
        """problem — почему sing-box не запускается при включённой маршрутизации."""
        self._router.apply(config)
        if problem:
            self.status = Status(State.FAILED, problem)
            self._emit("tun")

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
            self._emit("tun")
        elif kind == "log":
            self._emit("log", data["line"])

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
            self._emit("error", "Запущены программы, которые тоже перехватывают трафик: " + ", ".join(self.conflicts)
                       + ". Правила XrayHub действуют не для всех приложений — как настроить, на странице «Правила».")
        self._emit("tun")
