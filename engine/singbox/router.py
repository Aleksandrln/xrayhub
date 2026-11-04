"""Маршрутизация по приложениям: процесс sing-box с TUN. Новый конфиг — перезапуск процесса."""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Callable

from common import loopback
from common.texts import T
from engine.status import State
from .program import ClashApi, SingBox

_POLL_INTERVAL = 2.0
_RETRY_DELAYS = (1, 2, 4, 8, 16, 30)
_STABLE_SEC = 60
_UPTIME = re.compile(r"^([A-Z]+)\[\d+\]")  # INFO[0005]: секунды от запуска sing-box


# on_event(kind, data):
#   "state"  {"state": State, "detail": str}
#   "log"    {"line": str}   — вывод sing-box с префиксом [sing-box], без секунд от запуска
_Callback = Callable[[str, dict], None]


class Router:
    """Один процесс sing-box. Методы блокирующие и потокобезопасные, события — из фоновых потоков.

    Конфиг пишется в config_path и перед запуском проверяется `sing-box check`: невалидный конфиг
    не запускается (FAILED без повторов). Процесс, упавший в работе, перезапускается с паузой 1…30 с."""

    def __init__(self, exe: str, config_path: Path, on_event: _Callback) -> None:
        self._on_event = on_event
        self._box = SingBox(exe, on_line=self._on_output)
        self._path = config_path
        self._config: dict | None = None
        self._state = State.STOPPED
        self._lock = threading.RLock()
        self._watch: threading.Thread | None = None
        self._wake = threading.Event()
        self._restart_at = 0.0
        self._attempt = 0
        self._started_at = 0.0

    @property
    def api(self) -> ClashApi | None:
        """Clash API работающего процесса или None."""
        return self._box.api if self._state == State.RUNNING else None

    def apply(self, config: dict | None) -> None:
        """Запустить sing-box с config; тот же конфиг работающий процесс не перезапускает. None — остановить."""
        with self._lock:
            if config is None:
                self.stop()
                return
            if config == self._config and self._state in (State.RUNNING, State.STARTING):
                return
            self._config = config
            self._attempt = 0
            self._launch()
            if not self._watch or not self._watch.is_alive():
                self._watch = threading.Thread(target=self._watchdog, name="sing-box-watchdog", daemon=True)
                self._watch.start()

    def stop(self) -> None:
        with self._lock:
            self._config = None
            self._wake.set()
            self._box.stop()
            if self._state != State.STOPPED:
                self._set_state(State.STOPPED)

    def close(self) -> None:
        """Выход из приложения (общий интерфейс с host.RemoteRouter)."""
        self.stop()

    # --- внутреннее ---

    def _notify(self, kind: str, data: dict) -> None:
        try:
            self._on_event(kind, data)
        except Exception:  # noqa: BLE001 — ошибка в подписчике не должна ронять управление процессом
            pass

    def _on_output(self, line: str) -> None:
        self._notify("log", {"line": "[sing-box] " + _UPTIME.sub(r"\1", line, count=1)})

    def _set_state(self, state: State, detail: str = "") -> None:
        self._state = state
        self._notify("state", {"state": state, "detail": detail})

    def _launch(self) -> None:
        self._box.stop()  # TUN и порт Clash API прежнего процесса заняты до его завершения
        self._restart_at = 0.0
        self._set_state(State.STARTING)
        cfg = self._config
        api = cfg["experimental"]["clash_api"]
        port = int(api["external_controller"].rsplit(":", 1)[1])
        if not loopback.port_free(port):   # иначе wait_api примет ответ чужого процесса за свой
            self._fail(T.singbox.api_port_busy.format(port=port))
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), "utf-8")
            if err := self._box.check(self._path):
                self._set_state(State.FAILED, T.singbox.check_failed.format(error=err))
                self._notify("log", {"line": f"[sing-box] check: {err}"})
                return
            self._box.start(self._path, port, api["secret"])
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
        self._started_at = time.monotonic()
        self._set_state(State.RUNNING)

    def _fail(self, detail: str) -> None:
        self._set_state(State.FAILED, detail)
        delay = _RETRY_DELAYS[min(self._attempt, len(_RETRY_DELAYS) - 1)]
        self._attempt += 1
        self._restart_at = time.monotonic() + delay
        self._notify("log", {"line": T.singbox.retry.format(detail=detail.splitlines()[0], delay=delay)})

    def _watchdog(self) -> None:
        while True:
            self._wake.wait(_POLL_INTERVAL)
            self._wake.clear()
            with self._lock:
                if self._config is None:
                    return
                if self._state == State.FAILED and self._restart_at and time.monotonic() >= self._restart_at:
                    self._restart_at = 0.0
                    self._launch()
                elif self._state == State.RUNNING:
                    if not self._box.alive:
                        self._fail(T.singbox.exited.format(code=self._box.returncode, lines=self._box.last_lines(8)))
                    elif time.monotonic() - self._started_at > _STABLE_SEC:
                        self._attempt = 0
