"""sing-box с правами администратора при обычных правах приложения.

TUN требует прав администратора, а XrayHub работает без них. Через UAC запускается только посредник
(`run.pyw --tun-helper <порт> <токен>`): он подключается к 127.0.0.1:<порт> приложения, предъявляет
токен и держит `Router` — процесс sing-box. По сокету — строки JSON:
  приложение → посредник  {"init": {"exe", "config_path"}}, {"apply": конфиг | null}
  посредник → приложение  {"token"}, затем события Router {"kind", "data"}
Сокет закрылся (XrayHub завершился или упал) — посредник останавливает sing-box и выходит.
"""
from __future__ import annotations

import secrets
import socket
import threading
from pathlib import Path
from typing import Callable

from common import loopback
from common.loopback import JsonLines
from common.runtime.singbox import ClashApi
from .core import State
from .router import Router
from .singconf import CACHE_FILE

HELPER_FLAG = "--tun-helper"
_ACCEPT_TIMEOUT = 120  # ответ на запрос UAC может занять время
# Что посредник с правами администратора соглашается запустить: только конфиг singconf; файл — только cache_file
# с фиксированным именем в каталоге конфига.
_ALLOWED = {"log", "dns", "inbounds", "outbounds", "route", "experimental"}


def _check_config(config: dict) -> None:
    """ValueError — конфиг не похож на собранный singconf (например, пишет файлы от имени администратора)."""
    exp = config.get("experimental", {})
    api = exp.get("clash_api", {})
    if (set(config) - _ALLOWED or "output" in config.get("log", {}) or set(exp) != {"clash_api", "cache_file"}
            or set(api) != {"external_controller", "secret"}
            or not str(api["external_controller"]).startswith(f"{loopback.HOST}:")
            or exp["cache_file"] != {"enabled": True, "path": CACHE_FILE, "store_fakeip": True}):
        raise ValueError("конфиг отклонён посредником")


def main(argv: list[str]) -> None:
    """Точка входа посредника: argv — [HELPER_FLAG, порт, токен]."""
    i = argv.index(HELPER_FLAG)
    port, token = int(argv[i + 1]), argv[i + 2]
    link = JsonLines(loopback.connect(port, timeout=10))
    link.sock.settimeout(None)

    def send(kind: str, data: dict) -> None:
        if kind == "state":
            data = {**data, "state": data["state"].value}
        link.send({"kind": kind, "data": data})

    router: Router | None = None
    try:
        link.send({"token": token})
        for msg in link:
            if "init" in msg:
                router = Router(msg["init"]["exe"], Path(msg["init"]["config_path"]), send)
            elif "apply" in msg and router:
                try:
                    if msg["apply"] is not None:
                        _check_config(msg["apply"])
                    router.apply(msg["apply"])
                except ValueError as e:
                    router.stop()
                    send("state", {"state": State.FAILED, "detail": str(e)})
    except (OSError, ValueError):
        pass  # приложение пропало — остановиться
    finally:
        if router:
            router.stop()
        link.close()


class RemoteRouter:
    """Интерфейс `Router`, а sing-box — в посреднике с правами администратора.

    spawn(args) запускает посредник с правами администратора (через UAC) и возвращает False, если
    запуск отклонён. Посредник живёт, пока не вызван `close`: повторный запуск sing-box не спрашивает
    UAC снова. После отказа UAC посредник не запрашивается, пока не сброшен `declined`."""

    def __init__(self, exe: str, config_path: Path, on_event: Callable[[str, dict], None],
                 spawn: Callable[[list[str]], bool]) -> None:
        self._exe, self._path, self._on_event, self._spawn = exe, config_path, on_event, spawn
        self._link: JsonLines | None = None
        self._lock = threading.RLock()
        self._config: dict | None = None
        self._state = State.STOPPED
        self.declined = False

    @property
    def api(self) -> ClashApi | None:
        if self._state != State.RUNNING or not self._config:
            return None
        api = self._config["experimental"]["clash_api"]
        return ClashApi(int(api["external_controller"].rsplit(":", 1)[1]), api["secret"])

    def apply(self, config: dict | None) -> None:
        with self._lock:
            if config is None and self._link is None:
                self._config = None
                if self._state != State.STOPPED:
                    self._set_state(State.STOPPED)
                return
            if self._link is None and not self._connect():
                return
            self._config = config
            self._send({"apply": config})

    def stop(self) -> None:
        self.apply(None)

    def close(self) -> None:
        """Остановить sing-box и завершить посредник."""
        with self._lock:
            if self._link:
                self._send({"apply": None})
                self._drop()

    # --- внутреннее ---

    def _emit(self, kind: str, data: dict) -> None:
        try:
            self._on_event(kind, data)
        except Exception:  # noqa: BLE001 — ошибка в подписчике не должна ронять связь с посредником
            pass

    def _set_state(self, state: State, detail: str = "") -> None:
        self._state = state
        self._emit("state", {"state": state, "detail": detail})

    def _connect(self) -> bool:
        if self.declined:
            self._set_state(State.FAILED, "нужны права администратора: запрос UAC отклонён")
            return False
        token = secrets.token_hex(16)
        with loopback.listen() as srv:
            srv.settimeout(_ACCEPT_TIMEOUT)
            self._set_state(State.STARTING)
            if not self._spawn([HELPER_FLAG, str(srv.getsockname()[1]), token]):
                self.declined = True
                self._set_state(State.FAILED, "нужны права администратора: запрос UAC отклонён")
                return False
            try:
                while not (link := self._accept(srv, token)):
                    pass   # чужое подключение: ждать своё
            except OSError:
                self.declined = True  # запрос UAC оставлен без ответа — не повторять его на каждое изменение
                self._set_state(State.FAILED, "процесс с правами администратора не подключился")
                return False
        self._link = link
        self._send({"init": {"exe": self._exe, "config_path": str(self._path)}})
        threading.Thread(target=self._read, args=(link,), name="tun-helper", daemon=True).start()
        return True

    @staticmethod
    def _accept(srv: socket.socket, token: str) -> JsonLines | None:
        """Подключение посредника с токеном или None — чужое. OSError — таймаут ожидания."""
        conn, _ = srv.accept()
        conn.settimeout(10)
        link = JsonLines(conn)
        try:
            ok = (link.recv() or {}).get("token") == token
        except (OSError, ValueError):
            ok = False
        if not ok:
            link.close()
            return None
        conn.settimeout(None)
        return link

    def _send(self, msg: dict) -> None:
        try:
            self._link.send(msg)
        except OSError as e:
            self._drop()
            self._set_state(State.FAILED, f"связь с процессом sing-box потеряна: {e}")

    def _drop(self) -> None:
        if self._link:
            self._link.close()
        self._link = None

    def _read(self, link: JsonLines) -> None:
        try:
            for msg in link:
                data = msg["data"]
                if msg["kind"] == "state":
                    self._state = data["state"] = State(data["state"])
                self._emit(msg["kind"], data)
        except (OSError, ValueError, KeyError):
            pass
        with self._lock:
            if self._link is link:   # посредник завершился сам, а не через close
                self._drop()
                self._set_state(State.FAILED, "процесс с правами администратора завершился")
