"""Роутер (sing-box) с правами администратора при обычных правах приложения.

TUN требует прав администратора, а XrayHub работает без них. Через UAC запускается только посредник
(командная строка — common/runtime/helper.py): он подключается к 127.0.0.1:<порт> приложения, предъявляет
токен и держит `Router` — процесс sb-router. По сокету — строки JSON:
  приложение → посредник  {"init": {"exe", "config_path"}}, {"apply": конфиг | null, "state": правила, "lang": код языка},
                          {"ask": команда роутеру, "n": номер}, {"guard": guard.Args} — запустить сторожа обновления
  посредник → приложение  {"token"}, затем события Router {"kind", "data"} и ответы на ask {"n", …} или {"n", "error"}
Язык сообщений посредника — "lang" последнего apply (common.texts.current приложения).
Сокет закрылся (XrayHub завершился или упал) — посредник останавливает роутер и выходит.
"""
from __future__ import annotations

import secrets
import threading
from dataclasses import asdict
from pathlib import Path

from common import applog, loopback, texts, winapi
from common.loopback import JsonLines
from common.runtime import guard, helper
from common.texts import T
from engine.status import CoreEvent, CoreEvents, EventCb, State
from .program import Answers, RouterError
from .router import BaseRouter, Router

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

    # консоли и файла лога у посредника нет: его сбои — в лог приложения
    applog.forward(lambda text: send(CoreEvent.LOG, {"line": T.singbox.helper_crash.format(error=text)}))
    router: Router | None = None
    try:
        link.send({"token": args.token})
        for msg in link:
            if "init" in msg:
                router = Router(msg["init"]["exe"], Path(msg["init"]["config_path"]), send)
            elif "guard" in msg:
                guard.start(guard.Args(**msg["guard"]))
            elif "apply" in msg and router:
                if msg["lang"] != texts.current():
                    texts.use(msg["lang"])
                router.apply(msg["apply"], msg["state"])
            elif "ask" in msg and router:
                try:
                    reply = router.ask(msg["ask"])
                except RouterError as e:
                    reply = {"error": str(e)}
                link.send(reply | {"n": msg["n"]})
    except Exception as e:  # noqa: BLE001 — остановить роутер и выйти; приложение пропало — crash отдать некому
        applog.crash(T.app.crash_unhandled, e)
    finally:
        if router:
            router.stop()
        link.close()


class RemoteRouter(BaseRouter):
    """Роутер — в посреднике с правами администратора.

    Посредник запускается через UAC (`helper.spawn`) и живёт, пока не вызван `close`: повторный запуск
    роутера не спрашивает UAC снова. После отказа UAC посредник не запрашивается, пока не сброшен `declined`;
    после `close` — никогда (задача, начатая до выхода, не запросит UAC снова)."""

    def __init__(self, exe: str, config_path: Path, on_event: EventCb) -> None:
        self._exe, self._path, self._events = exe, config_path, CoreEvents(on_event)
        self._link: JsonLines | None = None
        self._handle = 0   # дескриптор процесса посредника (winapi.wait_process)
        self._closed = False
        self._lock = threading.RLock()
        self._answers = Answers()

    @property
    def running(self) -> bool:
        return self._events.state == State.RUNNING

    def apply(self, config: dict | None, state: dict | None = None) -> None:
        with self._lock:
            if config is None and self._link is None:
                if self._events.state != State.STOPPED and not self.declined:  # отказ UAC остаётся в состоянии
                    self._events.set_state(State.STOPPED)
                return
            if self._link is None and not self._connect():
                return
            self._send({"apply": config, "state": state, "lang": texts.current()})

    def ask(self, command: dict) -> dict:
        link = self._link
        if not (link and self.running):
            raise RouterError(T.singbox.not_running)
        return self._answers.ask(lambda c: link.send({"ask": command, "n": c["n"]}), command)

    def stop(self) -> None:
        self.apply(None)

    def start_guard(self, args: guard.Args) -> None:
        with self._lock:
            if self._link:
                self._send({"guard": asdict(args)})
            if not self._link:
                raise OSError(T.singbox.helper_exited)

    def close(self) -> None:
        """Остановить роутер и дождаться выхода посредника: после close файлы программы свободны (обновление)."""
        with self._lock:
            self._closed = True
            if self._link:
                self.stop()
                self._drop()
            process, self._handle = self._handle, 0
        winapi.wait_process(process, _EXIT_TIMEOUT)

    # --- внутреннее ---

    def _connect(self) -> bool:
        if self._closed:
            return False
        if self.declined:
            self._events.set_state(State.FAILED, T.singbox.uac_denied)
            return False
        token = secrets.token_hex(16)
        with loopback.listen() as srv:
            srv.settimeout(_ACCEPT_TIMEOUT)
            self._events.set_state(State.STARTING)
            winapi.wait_process(self._handle, 0)   # дескриптор прежнего посредника: только закрыть
            self._handle = helper.spawn(helper.Args(srv.getsockname()[1], token))
            if not self._handle:
                self.declined = True
                self._events.set_state(State.FAILED, T.singbox.uac_denied)
                return False
            try:
                link, _ = loopback.accept(srv, token)
            except OSError:
                self.declined = True  # запрос UAC оставлен без ответа — не повторять его на каждое изменение
                self._events.set_state(State.FAILED, T.singbox.helper_no_connect)
                return False
        self._link = link
        self._send({"init": {"exe": self._exe, "config_path": str(self._path)}})
        threading.Thread(target=self._read, args=(link,), name="tun-helper", daemon=True).start()
        return True

    def _send(self, msg: dict) -> None:
        try:
            self._link.send(msg)
        except OSError as e:
            self._drop()
            self._events.set_state(State.FAILED, T.singbox.helper_lost.format(error=e))

    def _drop(self) -> None:
        if self._link:
            self._link.close()
        self._link = None

    def _read(self, link: JsonLines) -> None:
        try:
            for msg in link:
                if "kind" not in msg:
                    self._answers.put(msg)
                    continue
                kind, data = CoreEvent(msg["kind"]), msg["data"]
                if kind == CoreEvent.STATE:
                    self._events.set_state(State(data["state"]), data["detail"], data["retry"])
                else:
                    self._events.send(kind, data)
        except (OSError, ValueError, KeyError):
            pass
        self._answers.fail(T.singbox.helper_exited)
        with self._lock:
            if self._link is link:   # посредник завершился сам, а не через close
                self._drop()
                self._events.set_state(State.FAILED, T.singbox.helper_exited)
