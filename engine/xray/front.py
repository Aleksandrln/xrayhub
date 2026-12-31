"""Передние процессы портов групп: на каждый порт — свой xray (mixed на порту группы → VLESS в хаб основного
процесса). Основной xray открытые соединения не закрывает ни при смене сервера, ни при удалении входа, поэтому порт
слушает отдельный процесс: его перезапуск или остановка закрывает соединения только этого порта."""
from __future__ import annotations

import contextlib
import threading
from typing import Callable, Iterator

from common import loopback
from common.texts import T
from engine.backoff import Backoff
from engine.status import CoreEvent, CoreEvents, EventCb
from .config import FrontSpec, front_config
from .program import Xray, log_line, start_error

_CHECK_EVERY = 2.0
_OPEN_TIMEOUT = 5  # с: передний открывает порт


class _Front:
    def __init__(self, exe: str, port: int, spec: FrontSpec, on_line: Callable[[str], None]) -> None:
        self.port, self.spec = port, spec
        self.xray = Xray(exe, on_line)
        self.opened = False  # порт открыт; запускается или не работает — False
        self.error = ""      # почему не работает; пусто — слушает порт или запускается
        self.backoff = Backoff()


class Fronts:
    """apply, restart, stop, close — из однопоточного пула ops (блокирующие: запуск ждёт, пока порт откроется). Упавший
    или не запустившийся передний перезапускает свой поток (watchdog) с паузой Backoff. События: FRONT — порт
    открыт или почему нет, LOG — вывод с префиксом «[xray :порт]»."""

    def __init__(self, exe: str, on_event: EventCb, loglevel: str = "warning") -> None:
        self._exe, self._events, self._loglevel = exe, CoreEvents(on_event), loglevel
        self._fronts: dict[int, _Front] = {}
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._watch: threading.Thread | None = None
        self._closed = False

    def up(self, port: int) -> bool:
        """Передний порта запущен и открыл порт."""
        f = self._fronts.get(port)
        return bool(f and f.opened and f.xray.alive)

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
                    f.backoff.reset()
                    self._start(f)

    @contextlib.contextmanager
    def temporary(self, spec: FrontSpec) -> Iterator[int]:
        """Передний на свободном порту на время with — запросы программы через группу без порта. OSError — не
        открылся. Из любого потока."""
        port = loopback.free_port()
        with Xray(self._exe, self._output(port)) as x:
            if detail := self._open(x, port, spec):
                self._events.log(T.xray.front_failed_log.format(port=port, error=detail))
                raise OSError(T.xray.front_failed)
            yield port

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
        return lambda line: self._events.log(log_line(prefix, line))

    def _open(self, x: Xray, port: int, spec: FrontSpec) -> str:
        """Запустить x и дождаться порта; пусто — слушает, иначе причина для лога, x остановлен. OSError — нет файла."""
        x.start(front_config(port, spec, self._loglevel))
        if x.wait_until(lambda: loopback.listening(port), _OPEN_TIMEOUT, 0.02):
            return ""
        if x.alive:
            x.stop()
            return T.xray.front_timeout.format(sec=_OPEN_TIMEOUT)
        return T.xray.exited_at_start.format(lines=x.last_lines(8))

    def _start(self, f: _Front, check_busy: bool = False) -> None:
        """check_busy — порт, который не слушал свой передний: занят ли он другой программой. После своего процесса
        не проверяется: ОС может освободить порт не сразу."""
        f.opened = False
        if check_busy and not loopback.port_free(f.port):
            self._failed(f, T.xray.port_busy, T.xray.port_busy)
            return
        try:
            detail = self._open(f.xray, f.port, f.spec)
        except OSError as e:
            self._failed(f, start_error(e), T.xray.front_failed, retry=False)
            return
        if detail:
            self._failed(f, detail, T.xray.front_failed)
            return
        f.error, f.opened = "", True
        f.backoff.started()
        self._events.send(CoreEvent.FRONT, {"port": f.port, "ok": True, "error": ""})

    def _failed(self, f: _Front, detail: str, error: str, retry: bool = True) -> None:
        """detail — в лог, error — у группы. retry False — запуск не поможет (нет файла): ждать новой спецификации."""
        self._events.log(T.xray.front_failed_log.format(port=f.port, error=detail))
        if retry:
            self._events.log(T.xray.front_retry.format(port=f.port, delay=f.backoff.failed()))
        else:
            f.backoff.give_up()
        if f.error != error:
            f.error = error
            self._events.send(CoreEvent.FRONT, {"port": f.port, "ok": False, "error": error})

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
                    if f.error:
                        if f.backoff.due:
                            self._start(f, check_busy=f.error == T.xray.port_busy)
                    elif f.xray.alive:
                        f.backoff.running()
                    else:
                        self._failed(f, T.xray.exited.format(code=f.xray.returncode, lines=f.xray.last_lines(8)),
                                     T.xray.front_failed)
