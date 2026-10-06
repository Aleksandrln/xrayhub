"""Маршрутизация по приложениям: sing-box (напрямую или через посредника с UAC) и его конфиг."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from common import loopback, winapi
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

# Программы со своим TUN: конфликтуют с маршрутизацией. Proxifier — отдельное предупреждение (_warn_conflicts).
_CONFLICTS = {"happ.exe": "Happ", "hiddify.exe": "Hiddify", "hiddifycli.exe": "Hiddify"}


class Tun:
    """Конфиг считается в update — в пуле Controller._ops (цели правил зависят от поднятых портов),
    router трогает только свой однопоточный пул tun: запуск sing-box и UAC долгие."""

    def __init__(self, settings: Settings, config_path: Path, emit: Emit) -> None:
        self._emit = emit
        self._config_path = config_path
        self.status = Status()
        self._looped: set[str] = set()  # программы-прокси из _local_proxies, уже записанные в «Лог»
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

    def update(self, s: Settings, routes: list[singconf.Route], default: int | str, local: set[int]) -> None:
        """Правила → конфиг sing-box; default — куда идёт остальное (порт, DIRECT или BLOCK); local — порты
        на этом компьютере, к которым xray подключается ради серверов групп (Server.local_ports). Маршрутизация
        выключена — sing-box останавливается."""
        config, problem = None, ""
        if s.routing_enabled:
            ok, msg = exes.check_singbox(s.singbox_path)
            problem = "" if ok else msg
        if s.routing_enabled and not problem:
            own = {Path(p).name for p in (s.xray_path, s.singbox_path, exes.exe_name("xray"),
                                          exes.exe_name("sing-box")) if p}
            protect = sorted(own | self._local_proxies(local, own))
            config = singconf.config(routes, default, protect, s.clash_api_port, s.clash_api_secret,
                                     s.loglevel, loopback.ipv6())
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

    def _local_proxies(self, ports: set[int], own: set[str]) -> set[str]:
        """Программы, которые слушают порты ports (как авто-правила Proxifier): их трафик всегда идёт напрямую, иначе
        он вернётся в TUN и по правилу снова в xray — петля. Новая программа — строка в «Лог»."""
        listening = winapi.listeners() if ports else {}
        skip = {n.lower() for n in own}
        found = {p: n for p in sorted(ports) if (n := listening.get(p)) and n.lower() not in skip}
        for p, name in found.items():
            if name not in self._looped:
                self._emit("log", f"[xrayhub] {name} слушает порт {p} сервера группы на этом компьютере — "
                                  "его трафик всегда напрямую (защита от петли)")
        self._looped = set(found.values())
        return self._looped

    def _warn_conflicts(self, singbox_path: str) -> None:
        own = Path(singbox_path).resolve()
        found, proxifier = set(), False
        for name, path in winapi.processes():
            if name.lower() == "proxifier.exe":
                proxifier = True
            elif name.lower() in _CONFLICTS:
                found.add(_CONFLICTS[name.lower()])
            elif name.lower() in ("sing-box.exe", "sing-box") and (not path or Path(path).resolve() != own):
                found.add(path or name)  # проверка — пока свой sing-box не запущен; путь чужого с правами не прочитать
        if found:
            self._emit("error", "Запущены программы, которые тоже перехватывают трафик: " + ", ".join(sorted(found))
                       + ". Их TUN-режим конфликтует с маршрутизацией — выключите его.")
        if proxifier:
            self._emit("error", "Запущен Proxifier: он перехватывает соединения раньше — правила XrayHub не действуют "
                                "для его приложений. Для sing-box.exe и xray.exe в нём нужно правило Direct, "
                                "иначе возможна петля.")
