"""Передние процессы портов групп: на каждый порт — свой xray (mixed на порту группы → VLESS в хаб основного
процесса). Основной xray открытые соединения не закрывает ни при смене сервера, ни при удалении входа, поэтому порт
слушает отдельный процесс: его перезапуск или остановка закрывает соединения только этого порта."""
from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass
from typing import Callable

from common import loopback
from common.texts import T
from engine.status import CoreEvent
from . import config as xray_config
from .core import BACKOFF, EventCb
from .program import Xray, log_line, start_error

_CHECK_EVERY = 2.0
_OPEN_TIMEOUT = 5  # с: передний открывает порт


@dataclass(frozen=True)
class FrontSpec:
    """Конфиг переднего процесса: при той же спецификации процесс не перезапускается."""
    listen: str
    hub_port: int
    user_id: str


class _Front:
    def __init__(self, exe: str, port: int, spec: FrontSpec, on_line: Callable[[str], None]) -> None:
        self.port, self.spec = port, spec
        self.xray = Xray(exe, on_line)
        self.error = ""            # почему не работает; пусто — слушает порт
        self.attempt = 0
        self.retry_at = math.inf   # когда пробовать снова после сбоя


class Fronts:
    """apply, restart, stop, close — из однопоточного пула ops (блокирующие: запуск ждёт, пока порт откроется). Упавший
    или не запустившийся передний перезапускает свой поток (watchdog) с паузой BACKOFF. События: FRONT — порт
    открыт или почему нет, LOG — вывод с префиксом «[xray :порт]»."""

    def __init__(self, exe: str, on_event: EventCb, loglevel: str = "warning") -> None:
        self._exe, self._on_event, self._loglevel = exe, on_event, loglevel
        self._fronts: dict[int, _Front] = {}
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._watch: threading.Thread | None = None
        self._closed = False

    def up(self, port: int) -> bool:
        """Передний порта запущен и открыл порт."""
        f = self._fronts.get(port)
        return bool(f and not f.error and f.xray.alive)

    def apply(self, want: dict[int, FrontSpec]) -> None:
        """Передние процессы портов want: лишние останавливаются, новые и с другой спецификацией запускаются."""
        with self._lock:
            for port in [p for p in self._fronts if p not in want]:
                self._fronts.pop(port).xray.stop()
            for port, spec in want.items():
                f = self._fronts.get(port)
                if f and f.spec == spec:
                    continue
                if f:
                    f.xray.stop()
                self._fronts[port] = f = _Front(self._exe, port, spec, self._output(port))
                self._start(f, check_busy=True)
            self._ensure_watch()

    def restart(self, ports: set[int]) -> None:
        """Закрыть открытые соединения портов: процесс запускается заново."""
        with self._lock:
            for port in ports:
                if f := self._fronts.get(port):
                    f.xray.stop()
                    f.attempt = 0
                    self._start(f)

    def stop(self) -> None:
        """Остановить все передние; apply запускает их снова."""
        with self._lock:
            for f in self._fronts.values():
                f.xray.stop()
            self._fronts.clear()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._wake.set()
            self.stop()

    def _output(self, port: int) -> Callable[[str], None]:
        prefix = f"[xray :{port}] "
        return lambda line: self._notify(CoreEvent.LOG, {"line": log_line(prefix, line)})

    def _notify(self, kind: CoreEvent, data: dict) -> None:
        try:
            self._on_event(kind, data)
        except Exception:  # noqa: BLE001 — ошибка в подписчике не должна ронять поток
            pass

    def _start(self, f: _Front, check_busy: bool = False) -> None:
        """check_busy — порт, который не слушал свой передний: занят ли он другой программой. После своего процесса
        не проверяется: ОС может освободить порт не сразу."""
        if check_busy and not loopback.port_free(f.port):
            self._failed(f, T.xray.port_busy, T.xray.port_busy)
            return
        cfg = xray_config.front_config(f.port, f.spec.listen, f.spec.hub_port, f.spec.user_id, self._loglevel)
        try:
            f.xray.start(cfg)
        except OSError as e:
            self._failed(f, start_error(e), T.xray.front_failed, retry=False)
            return
        if not f.xray.wait_until(lambda: loopback.listening(f.port), _OPEN_TIMEOUT, 0.02):
            if f.xray.alive:
                f.xray.stop()
                detail = T.xray.front_timeout.format(sec=_OPEN_TIMEOUT)
            else:
                detail = T.xray.exited_at_start.format(lines=f.xray.last_lines(8))
            self._failed(f, detail, T.xray.front_failed)
            return
        f.error, f.retry_at = "", math.inf
        self._notify(CoreEvent.FRONT, {"port": f.port, "ok": True, "error": ""})

    def _failed(self, f: _Front, detail: str, error: str, retry: bool = True) -> None:
        """detail — в лог, error — у группы. retry False — запуск не поможет (нет файла): ждать новой спецификации."""
        self._notify(CoreEvent.LOG, {"line": T.xray.front_failed_log.format(port=f.port, error=detail)})
        f.retry_at = math.inf
        if retry:
            delay = BACKOFF[min(f.attempt, len(BACKOFF) - 1)]
            f.attempt += 1
            f.retry_at = time.monotonic() + delay
            self._notify(CoreEvent.LOG, {"line": T.xray.front_retry.format(port=f.port, delay=delay)})
        if f.error != error:
            f.error = error
            self._notify(CoreEvent.FRONT, {"port": f.port, "ok": False, "error": error})

    def _ensure_watch(self) -> None:
        if not self._watch or not self._watch.is_alive():
            self._watch = threading.Thread(target=self._watchdog, name="xray-fronts", daemon=True)
            self._watch.start()

    def _watchdog(self) -> None:
        while not self._closed:
            self._wake.wait(_CHECK_EVERY)
            with self._lock:
                if self._closed:
                    return
                for f in self._fronts.values():
                    if not f.error and not f.xray.alive:
                        self._failed(f, T.xray.exited.format(code=f.xray.returncode, lines=f.xray.last_lines(8)),
                                     T.xray.front_failed)
                    elif f.error and time.monotonic() >= f.retry_at:
                        self._start(f, check_busy=f.error == T.xray.port_busy)
