"""sing-box с правами администратора при обычных правах приложения.

TUN требует прав администратора, а XrayHub работает без них. Через UAC запускается только посредник
(`run.pyw --tun-helper <порт> <токен>`): он подключается к 127.0.0.1:<порт> приложения, предъявляет
токен и держит `Router` — процесс sing-box. По сокету — строки JSON:
  приложение → посредник  {"init": {"exe", "config_path"}}, {"apply": конфиг | null}
  посредник → приложение  {"token"}, затем события Router {"kind", "data"}
Сокет закрылся (XrayHub завершился или упал) — посредник останавливает sing-box и выходит.
"""
from __future__ import annotations

import contextlib
import json
import secrets
import socket
import threading
from pathlib import Path
from typing import Callable

from common.runtime.singbox import ClashApi
from .core import State
from .router import Router

HELPER_FLAG = "--tun-helper"
_ACCEPT_TIMEOUT = 120  # ответ на запрос UAC может занять время
# Что посредник с правами администратора соглашается запустить: только конфиг singconf, без путей к файлам.
_ALLOWED = {"log", "dns", "inbounds", "outbounds", "route", "experimental"}


def _check_config(config: dict) -> None:
    """ValueError — конфиг не похож на собранный singconf (например, пишет файлы от имени администратора)."""
    api = config.get("experimental", {}).get("clash_api", {})
    if (set(config) - _ALLOWED or "output" in config.get("log", {}) or set(config.get("experimental", {})) != {
            "clash_api"} or set(api) != {"external_controller", "secret"}
            or not str(api["external_controller"]).startswith("127.0.0.1:")):
        raise ValueError("конфиг отклонён посредником")


def main(argv: list[str]) -> None:
    """Точка входа посредника: argv — [HELPER_FLAG, порт, токен]."""
    i = argv.index(HELPER_FLAG)
    port, token = int(argv[i + 1]), argv[i + 2]
    with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
        sock.settimeout(None)
        f = sock.makefile("rwb")
        lock = threading.Lock()

        def send(kind: str, data: dict) -> None:
            if kind == "state":
                data = {**data, "state": data["state"].value}
            with lock:
                f.write(json.dumps({"kind": kind, "data": data}, ensure_ascii=False).encode() + b"\n")
                f.flush()

        with lock:
            f.write(json.dumps({"token": token}).encode() + b"\n")
            f.flush()
        router: Router | None = None
        try:
            for raw in f:
                msg = json.loads(raw)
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


class RemoteRouter:
    """Интерфейс `Router`, а sing-box — в посреднике с правами администратора.

    spawn(args) запускает посредник с правами администратора (через UAC) и возвращает False, если
    запуск отклонён. Посредник живёт, пока не вызван `close`: повторный запуск sing-box не спрашивает
    UAC снова. После отказа UAC посредник не запрашивается, пока не сброшен `declined`."""

    def __init__(self, exe: str, config_path: Path, on_event: Callable[[str, dict], None],
                 spawn: Callable[[list[str]], bool]) -> None:
        self._exe, self._path, self._on_event, self._spawn = exe, config_path, on_event, spawn
        self._conn: socket.socket | None = None
        self._file = None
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
            if config is None and self._conn is None:
                self._config = None
                if self._state != State.STOPPED:
                    self._set_state(State.STOPPED)
                return
            if self._conn is None and not self._connect():
                return
            self._config = config
            self._send({"apply": config})

    def stop(self) -> None:
        self.apply(None)

    def close(self) -> None:
        """Остановить sing-box и завершить посредник."""
        with self._lock:
            if self._conn:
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
        with socket.create_server(("127.0.0.1", 0)) as srv:
            srv.settimeout(_ACCEPT_TIMEOUT)
            self._set_state(State.STARTING)
            if not self._spawn([HELPER_FLAG, str(srv.getsockname()[1]), token]):
                self.declined = True
                self._set_state(State.FAILED, "нужны права администратора: запрос UAC отклонён")
                return False
            try:
                while True:
                    conn, _ = srv.accept()
                    conn.settimeout(10)
                    f = conn.makefile("rwb")
                    try:
                        ok = json.loads(f.readline() or b"{}").get("token") == token
                    except (OSError, ValueError):
                        ok = False
                    if ok:
                        break
                    conn.close()   # чужое подключение: ждать своё
            except OSError:
                self.declined = True  # запрос UAC оставлен без ответа — не повторять его на каждое изменение
                self._set_state(State.FAILED, "процесс с правами администратора не подключился")
                return False
        conn.settimeout(None)
        self._conn, self._file = conn, f
        self._send({"init": {"exe": self._exe, "config_path": str(self._path)}})
        threading.Thread(target=self._read, args=(conn, f), name="tun-helper", daemon=True).start()
        return True

    def _send(self, msg: dict) -> None:
        try:
            self._file.write(json.dumps(msg, ensure_ascii=False).encode() + b"\n")
            self._file.flush()
        except OSError as e:
            self._drop()
            self._set_state(State.FAILED, f"связь с процессом sing-box потеряна: {e}")

    def _drop(self) -> None:
        if self._conn:
            # shutdown, а не только close: makefile держит сокет открытым, посредник не увидел бы EOF
            with contextlib.suppress(OSError):
                self._conn.shutdown(socket.SHUT_RDWR)
            self._conn.close()
        self._conn = self._file = None

    def _read(self, conn: socket.socket, f) -> None:
        try:
            for raw in f:
                msg = json.loads(raw)
                data = msg["data"]
                if msg["kind"] == "state":
                    self._state = data["state"] = State(data["state"])
                self._emit(msg["kind"], data)
        except (OSError, ValueError, KeyError):
            pass
        with self._lock:
            if self._conn is conn:   # посредник завершился сам, а не через close
                self._drop()
                self._set_state(State.FAILED, "процесс с правами администратора завершился")
