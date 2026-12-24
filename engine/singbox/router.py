"""Маршрутизация по приложениям: процесс sing-box с TUN. Новый конфиг — перезапуск процесса."""
from __future__ import annotations

import json
import re
import threading
from abc import ABC, abstractmethod
from pathlib import Path

from common import loopback
from common.runtime import guard
from common.texts import T
from engine.backoff import Backoff
from engine.status import CoreEvents, EventCb, State
from .program import ClashApi, SingBox

_POLL_INTERVAL = 2.0
_UPTIME = re.compile(r"^([A-Z]+)\[\d+\]")  # INFO[0005]: секунды от запуска sing-box


def clash_access(config: dict) -> tuple[int, str]:
    """Порт и секрет Clash API из конфига sing-box."""
    api = config["experimental"]["clash_api"]
    return int(api["external_controller"].rsplit(":", 1)[1]), api["secret"]


class BaseRouter(ABC):
    """Управление sing-box, как его видит Tun. Процесс — свой (Router) или в посреднике (remote.RemoteRouter)."""
    declined = False   # запрос UAC отклонён или остался без ответа; у Router запроса нет

    @property
    @abstractmethod
    def api(self) -> ClashApi | None:
        """Clash API работающего процесса или None."""

    @abstractmethod
    def apply(self, config: dict | None) -> None:
        """Запустить sing-box с config; тот же конфиг работающий процесс не перезапускает. None — остановить."""

    @abstractmethod
    def start_guard(self, args: guard.Args) -> None:
        """Запустить сторожа обновления (guard.start) с правами администратора. OSError — не вышло."""

    @abstractmethod
    def close(self) -> None:
        """Выход из приложения: после close файлы программы свободны (обновление)."""


class Router(BaseRouter):
    """Один процесс sing-box. Методы блокирующие и потокобезопасные, события — из фоновых потоков:
    STATE и LOG (вывод sing-box — без секунд от запуска).

    Конфиг пишется в config_path и перед запуском проверяется `sing-box check`: невалидный конфиг
    не запускается (FAILED без повторов). Процесс, упавший в работе, перезапускается с паузой 1…30 с."""

    def __init__(self, exe: str, config_path: Path, on_event: EventCb) -> None:
        self._events = CoreEvents(on_event)
        self._box = SingBox(exe, on_line=self._on_output)
        self._path = config_path
        self._config: dict | None = None
        self._lock = threading.RLock()
        self._watch: threading.Thread | None = None
        self._wake = threading.Event()
        self._backoff = Backoff()

    @property
    def api(self) -> ClashApi | None:
        return self._box.api if self._events.state == State.RUNNING else None

    def apply(self, config: dict | None) -> None:
        with self._lock:
            if config is None:
                self.stop()
                return
            if config == self._config and self._events.state in (State.RUNNING, State.STARTING):
                return
            self._config = config
            self._backoff.reset()
            self._launch()
            if not self._watch or not self._watch.is_alive():
                self._watch = threading.Thread(target=self._watchdog, name="sing-box-watchdog", daemon=True)
                self._watch.start()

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
        self._box.stop()  # TUN и порт Clash API прежнего процесса заняты до его завершения
        self._events.set_state(State.STARTING)
        port, secret = clash_access(self._config)
        if not loopback.port_free(port):   # иначе wait_api примет ответ чужого процесса за свой
            self._fail(T.singbox.api_port_busy.format(port=port))
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(json.dumps(self._config, ensure_ascii=False, indent=1), "utf-8")
            if err := self._box.check(self._path):
                self._backoff.give_up()
                self._events.set_state(State.FAILED, T.singbox.check_failed.format(error=err))
                self._events.log(f"[sing-box] check: {err}")
                return
            self._box.start(self._path, port, secret)
        except (OSError, TimeoutError) as e:
            self._fail(T.singbox.start_failed.format(error=e))
            return
        if not self._box.wait_api(10):
            if self._box.alive:
                self._box.stop()
                self._fail(T.singbox.api_timeout)
            else:
                self._fail(T.singbox.exited_at_start.format(lines=self._box.last_lines(8)))
            return
        self._backoff.started()
        self._events.set_state(State.RUNNING)

    def _fail(self, detail: str) -> None:
        self._events.set_state(State.FAILED, detail)
        delay = self._backoff.failed()
        self._events.log(T.singbox.retry.format(detail=detail.splitlines()[0], delay=delay))

    def _watchdog(self) -> None:
        while True:
            self._wake.wait(_POLL_INTERVAL)
            self._wake.clear()
            with self._lock:
                if self._config is None:
                    return
                if self._events.state == State.FAILED and self._backoff.due:
                    self._launch()
                elif self._events.state == State.RUNNING:
                    if not self._box.alive:
                        self._fail(T.singbox.exited.format(code=self._box.returncode, lines=self._box.last_lines(8)))
                    else:
                        self._backoff.running()
