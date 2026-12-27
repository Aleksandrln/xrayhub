"""Маршрутизация по приложениям: процесс sb-router (sing-box с TUN). Новый конфиг — перезапуск процесса, новые
правила — нет."""
from __future__ import annotations

import json
import re
import threading
from abc import ABC, abstractmethod
from pathlib import Path

from common.runtime import guard
from common.texts import T
from engine.backoff import Backoff
from engine.status import CoreEvent, CoreEvents, EventCb, State
from .program import RouterError, SingBox

_POLL_INTERVAL = 2.0
_RETRY_DELAYS = (1, 1, 5, 10, 20, 30)  # с: первые три попытки — подряд, дальше паузы растут
_UPTIME = re.compile(r"^([A-Z]+)\[\d+\]")  # INFO[0005]: секунды от запуска sing-box


class BaseRouter(ABC):
    """Управление роутером, как его видит Tun. Процесс — свой (Router) или в посреднике (remote.RemoteRouter)."""
    declined = False   # запрос UAC отклонён или остался без ответа; у Router запроса нет

    @property
    @abstractmethod
    def running(self) -> bool:
        """Процесс работает: TUN поднят, команды принимаются."""

    @abstractmethod
    def apply(self, config: dict | None, state: dict | None = None) -> None:
        """Запустить роутер с конфигом sing-box и правилами state (engine.routing.plan.router_state); с тем же
        конфигом работающему передаются только правила. None — остановить. Итог — события STATE, REJECTED."""

    @abstractmethod
    def ask(self, command: dict) -> dict:
        """Команда работающему процессу (docs/router.md) и его ответ. RouterError — не выполнена."""

    @abstractmethod
    def start_guard(self, args: guard.Args) -> None:
        """Запустить сторожа обновления (guard.start) с правами администратора. OSError — не вышло."""

    @abstractmethod
    def close(self) -> None:
        """Выход из приложения: после close файлы программы свободны (обновление)."""


class Router(BaseRouter):
    """Один процесс sb-router. Методы блокирующие и потокобезопасные, события — из фоновых потоков: STATE, REJECTED
    (правила не приняты, действуют прежние) и LOG (вывод sing-box — без секунд от запуска). Не запустившийся или упавший
    процесс перезапускается с паузой _RETRY_DELAYS, с последними конфигом и правилами."""

    def __init__(self, exe: str, config_path: Path, on_event: EventCb) -> None:
        self._events = CoreEvents(on_event)
        self._box = SingBox(exe, on_line=self._on_output)
        self._path = config_path
        self._config: dict | None = None
        self._state: dict = {}
        self._lock = threading.RLock()
        self._watch: threading.Thread | None = None
        self._wake = threading.Event()
        self._backoff = Backoff(_RETRY_DELAYS)

    @property
    def running(self) -> bool:
        return self._events.state == State.RUNNING

    def apply(self, config: dict | None, state: dict | None = None) -> None:
        with self._lock:
            if config is None:
                self.stop()
                return
            same, self._config, self._state = config == self._config, config, state or {}
            if same and self.running:
                try:
                    self._box.apply(self._state)
                except RouterError as e:
                    self._events.send(CoreEvent.REJECTED, {"error": str(e)})
                return
            if not (same and self._events.state == State.FAILED):
                self._backoff.reset()  # правка правил при сбое — попытка сразу, пауза после неё — следующая по счёту
            self._launch()
            if not self._watch or not self._watch.is_alive():
                self._watch = threading.Thread(target=self._watchdog, name="router-watchdog", daemon=True)
                self._watch.start()

    def ask(self, command: dict) -> dict:
        if not self.running:
            raise RouterError(T.singbox.not_running)
        return self._box.ask(command)

    def stop(self) -> None:
        with self._lock:
            self._config = None
            self._wake.set()
            self._box.stop()
            if self._events.state != State.STOPPED:
                self._events.set_state(State.STOPPED)

    def start_guard(self, args: guard.Args) -> None:
        guard.start(args)

    def close(self) -> None:
        self.stop()

    # --- внутреннее ---

    def _on_output(self, line: str) -> None:
        self._events.log("[sing-box] " + _UPTIME.sub(r"\1", line, count=1))

    def _launch(self) -> None:
        self._box.stop()  # TUN прежнего процесса занят до его завершения
        self._events.set_state(State.STARTING)
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(json.dumps(self._config, ensure_ascii=False, indent=1), "utf-8")
            self._box.start(self._path, self._state)
        except (OSError, RouterError) as e:
            self._fail(T.singbox.start_failed.format(error=e))
            return
        self._backoff.started()
        self._events.set_state(State.RUNNING)

    def _fail(self, detail: str) -> None:
        delay = self._backoff.failed()
        self._events.set_state(State.FAILED, detail, delay)
        self._events.log(T.singbox.retry.format(detail=detail.splitlines()[0], delay=delay))

    def _watchdog(self) -> None:
        while True:
            self._wake.wait(min(_POLL_INTERVAL, self._backoff.left))
            self._wake.clear()
            with self._lock:
                if self._config is None:
                    return
                if self._events.state == State.FAILED and self._backoff.due:
                    self._launch()
                elif self.running:
                    if not self._box.alive:
                        self._fail(T.singbox.exited.format(code=self._box.returncode, lines=self._box.last_lines(8)))
                    else:
                        self._backoff.running()
