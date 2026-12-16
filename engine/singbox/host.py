"""sing-box с правами администратора при обычных правах приложения.

TUN требует прав администратора, а XrayHub работает без них. Через UAC запускается только посредник
(командная строка — common/runtime/helper.py): он подключается к 127.0.0.1:<порт> приложения, предъявляет
токен и держит `Router` — процесс sing-box. По сокету — строки JSON:
  приложение → посредник  {"init": {"exe", "config_path"}}, {"apply": конфиг | null, "lang": код языка}
  посредник → приложение  {"token"}, затем события Router {"kind", "data"}
Язык сообщений посредника — "lang" последнего apply (common.texts.current приложения).
Сокет закрылся (XrayHub завершился или упал) — посредник останавливает sing-box и выходит.
"""
from __future__ import annotations

import secrets
import socket
import threading
from pathlib import Path
from typing import Callable

from common import loopback, texts, winapi
from common.loopback import JsonLines
from common.runtime import helper
from common.texts import T
from engine.status import CoreEvent, State
from .program import ClashApi
from .router import Router

_ACCEPT_TIMEOUT = 120  # ответ на запрос UAC может занять время
_EXIT_TIMEOUT = 5      # с: close ждёт выхода посредника — до тех пор он держит файлы программы


def main(args: helper.Args) -> None:
    """Точка входа посредника."""
    link = JsonLines(loopback.connect(args.port, timeout=10))
    link.sock.settimeout(None)

    def send(kind: CoreEvent, data: dict) -> None:
        if kind == CoreEvent.STATE:
            data = {**data, "state": data["state"].value}
        link.send({"kind": kind, "data": data})

    router: Router | None = None
    try:
        link.send({"token": args.token})
        for msg in link:
            if "init" in msg:
                router = Router(msg["init"]["exe"], Path(msg["init"]["config_path"]), send)
            elif "apply" in msg and router:
                if msg["lang"] != texts.current():
                    texts.use(msg["lang"])
                try:
                    if not isinstance(msg["apply"], dict | None):
                        raise TypeError(T.singbox.not_json)
                    router.apply(msg["apply"])  # синтаксис проверяет sing-box check
                except (TypeError, ValueError) as e:
                    router.stop()
                    send(CoreEvent.STATE, {"state": State.FAILED, "detail": str(e)})
    except (OSError, ValueError):
        pass  # приложение пропало — остановиться
    finally:
        if router:
            router.stop()
        link.close()


class RemoteRouter:
    """Интерфейс `Router`, а sing-box — в посреднике с правами администратора.

    Посредник запускается через UAC (`helper.spawn`) и живёт, пока не вызван `close`: повторный запуск
    sing-box не спрашивает UAC снова. После отказа UAC посредник не запрашивается, пока не сброшен `declined`;
    после `close` — никогда (задача, начатая до выхода, не запросит UAC снова)."""

    def __init__(self, exe: str, config_path: Path, on_event: Callable[[CoreEvent, dict], None]) -> None:
        self._exe, self._path, self._on_event = exe, config_path, on_event
        self._link: JsonLines | None = None
        self._handle = 0   # дескриптор процесса посредника (winapi.wait_process)
        self._closed = False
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
                if self._state != State.STOPPED and not self.declined:  # причина отказа UAC остаётся в состоянии
                    self._set_state(State.STOPPED)
                return
            if self._link is None and not self._connect():
                return
            self._config = config
            self._send({"apply": config, "lang": texts.current()})

    def stop(self) -> None:
        self.apply(None)

    def close(self) -> None:
        """Остановить sing-box и дождаться выхода посредника: после close файлы программы свободны (обновление)."""
        with self._lock:
            self._closed = True
            if self._link:
                self._send({"apply": None, "lang": texts.current()})
                self._drop()
            process, self._handle = self._handle, 0
        winapi.wait_process(process, _EXIT_TIMEOUT)

    # --- внутреннее ---

    def _notify(self, kind: CoreEvent, data: dict) -> None:
        try:
            self._on_event(kind, data)
        except Exception:  # noqa: BLE001 — ошибка в подписчике не должна ронять связь с посредником
            pass

    def _set_state(self, state: State, detail: str = "") -> None:
        self._state = state
        self._notify(CoreEvent.STATE, {"state": state, "detail": detail})

    def _connect(self) -> bool:
        if self._closed:
            return False
        if self.declined:
            self._set_state(State.FAILED, T.singbox.uac_denied)
            return False
        token = secrets.token_hex(16)
        with loopback.listen() as srv:
            srv.settimeout(_ACCEPT_TIMEOUT)
            self._set_state(State.STARTING)
            winapi.wait_process(self._handle, 0)   # дескриптор прежнего посредника: только закрыть
            self._handle = helper.spawn(helper.Args(srv.getsockname()[1], token))
            if not self._handle:
                self.declined = True
                self._set_state(State.FAILED, T.singbox.uac_denied)
                return False
            try:
                while not (link := self._accept(srv, token)):
                    pass   # чужое подключение: ждать своё
            except OSError:
                self.declined = True  # запрос UAC оставлен без ответа — не повторять его на каждое изменение
                self._set_state(State.FAILED, T.singbox.helper_no_connect)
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
            self._set_state(State.FAILED, T.singbox.helper_lost.format(error=e))

    def _drop(self) -> None:
        if self._link:
            self._link.close()
        self._link = None

    def _read(self, link: JsonLines) -> None:
        try:
            for msg in link:
                kind, data = CoreEvent(msg["kind"]), msg["data"]
                if kind == CoreEvent.STATE:
                    self._state = data["state"] = State(data["state"])
                self._notify(kind, data)
        except (OSError, ValueError, KeyError):
            pass
        with self._lock:
            if self._link is link:   # посредник завершился сам, а не через close
                self._drop()
                self._set_state(State.FAILED, T.singbox.helper_exited)
